# Pre-baked CI container images built directly from the flake's pinned nixpkgs and rust-overlay.
# Eliminates per-job install-nix, cache-nix-action, apt-get, rustup, sccache, clang, protoc,
# wasm-bindgen, CEF, browser, pnpm store and crates.io downloads in GitHub Actions.
#
# Each image includes:
# - nix-ld at /lib64/ld-linux-x86-64.so.2 so GitHub's /__e/node24 and npm native addons work cleanly
# - Git LFS filter configured in /etc/gitconfig so `git lfs pull` materializes files out of the box
# - Chromium wrapped with --no-sandbox --disable-dev-shm-usage for unprivileged Docker runners
# - Pre-filled pnpm content-addressed store (/home/runner/.pnpm-store) from the flake's pinned hashes
# - Nightly Cranelift codegen backend (/opt/rust-cranelift) + mold + sccache for fast Rust dev/test builds
{ pkgs, catalystVendorDir }:
let
  inherit (pkgs) lib;
  root = ../..;
  native = import ../packages/bevy-explorer-native.nix { inherit pkgs; };
  catalystV8 = pkgs.callPackage ../packages/librusty-v8.nix { };

  # Minimal UTF-8 locales (C.UTF-8 + en_US.UTF-8 for PostgreSQL collation tests).
  locales = pkgs.glibcLocales.override {
    allLocales = false;
    locales = [ "C.UTF-8/UTF-8" "en_US.UTF-8/UTF-8" ];
  };

  # Python 3 with Pillow for tooling tests (e.g. test_satellite_map_publisher).
  python3Ci = pkgs.python3.withPackages (ps: [ ps.pillow ]);

  # Exact pnpm 12.21.0 (matching sites.nix / ui-gallery.nix store v11 layout) + thin corepack shim.
  pnpm24 = pkgs.pnpm-fleet.override {
    pnpm_12 = pkgs.pnpm_12.override { nodejs-slim = pkgs.nodejs-slim_24; };
  };
  corepackShim = pkgs.writeShellScriptBin "corepack" ''
    case "''${1:-}" in
      enable|prepare) exit 0 ;;
      pnpm|pnpm@*) shift; exec ${lib.getExe pnpm24} "$@" ;;
      *) echo "ci corepack shim: unsupported invocation: $*" >&2; exit 1 ;;
    esac
  '';

  # Chromium wrapper for unprivileged Docker CI containers (no SUID sandbox, limited /dev/shm).
  chromiumCi = pkgs.writeShellScriptBin "chromium" ''
    exec ${pkgs.chromium}/bin/chromium --no-sandbox --disable-dev-shm-usage "$@"
  '';

  # foundation-dev launcher that works inside the CI container without `nix develop`.
  foundationDev = pkgs.writeShellScriptBin "foundation-dev" ''
    root="''${FOUNDATION_DEV_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
    exec ${lib.getExe python3Ci} "$root/tooling/dev.py" "$@"
  '';

  # Read the already-maintained fetchPnpmDeps SRI hashes from sites.nix and ui-gallery.nix
  # so ci-images.nix introduces zero duplicate lockfile hashes.
  extractPnpmHash = path:
    let m = builtins.match ".*hash = \"(sha256-[^\"]+)\";.*" (builtins.readFile path);
    in assert m != null; builtins.head m;

  mkPnpmDeps = name: dir: hashPath:
    pkgs.fetchPnpmDeps {
      pname = "ci-pnpm-${name}";
      pnpm = pnpm24;
      src = lib.fileset.toSource {
        root = dir;
        fileset = lib.fileset.unions (map (p: dir + p) [ /package.json /pnpm-lock.yaml /pnpm-workspace.yaml ]);
      };
      fetcherVersion = 4;
      hash = extractPnpmHash hashPath;
    };

  sitesPnpmDeps = mkPnpmDeps "sites" (root + /apps/sites) ../packages/sites.nix;
  uiPnpmDeps = mkPnpmDeps "ui" (root + /library/ui) ../packages/ui-gallery.nix;

  # Merge pnpm v11 content-addressed stores + SQLite package_index into /home/runner/.pnpm-store.
  mkPnpmStore = name: depsList:
    pkgs.runCommand "ci-pnpm-store-${name}" { nativeBuildInputs = [ pkgs.gnutar pkgs.zstd pkgs.sqlite pkgs.gnused ]; } ''
      store="$out/home/runner/.pnpm-store"
      mkdir -p "$store/v11"
      ${lib.concatMapStringsSep "\n" (dep: ''
        tar --zstd --exclude='./v11/index.db.sql' --skip-old-files -xf "${dep}/pnpm-store.tar.zst" -C "$store"
        chmod -R u+w "$store"
        tar --zstd -xOf "${dep}/pnpm-store.tar.zst" ./v11/index.db.sql \
          | sed -e 's/^CREATE TABLE /CREATE TABLE IF NOT EXISTS /' \
                -e 's/^INSERT INTO /INSERT OR IGNORE INTO /' \
          | sqlite3 "$store/v11/index.db"
      '') depsList}
      chmod -R u+w "$store"
    '';

  pnpmStoreWeb = mkPnpmStore "web" [ sitesPnpmDeps uiPnpmDeps ];

  # Standard POSIX + GitHub Actions userland shared by all CI images.
  basePackages = with pkgs; [
    bashInteractive
    coreutils
    gnugrep
    gnused
    gawk
    findutils
    diffutils
    gnutar
    gzip
    zstd
    bzip2
    xz
    unzip
    which
    procps
    iproute2
    curl
    jq
    gnumake
    gitMinimal
    git-lfs
    gh
    ripgrep
    python3Ci
    openssh
    cacert
    tzdata
    nix-ld
  ];

  # Accounts matching GitHub-hosted Ubuntu's `runner` (UID 1001) + system gitconfig with LFS filters.
  accounts = pkgs.runCommand "ci-container-accounts" { } ''
    mkdir -p "$out/etc"
    cat > "$out/etc/passwd" <<'EOF'
root:x:0:0:root:/root:/bin/bash
runner:x:1001:1001:Runner:/home/runner:/bin/bash
EOF
    cat > "$out/etc/group" <<'EOF'
root:x:0:
runner:x:1001:
EOF
    printf 'hosts: files dns\npasswd: files\ngroup: files\n' > "$out/etc/nsswitch.conf"
    printf '127.0.0.1 localhost\n::1 localhost\n' > "$out/etc/hosts"
    cat > "$out/etc/gitconfig" <<'EOF'
[safe]
	directory = *
[filter "lfs"]
	clean = git-lfs clean -- %f
	smudge = git-lfs smudge -- %f
	process = git-lfs filter-process
	required = true
EOF
  '';

  # Fontconfig configuration for headless Chromium / Playwright rendering.
  fontconfigEtc = pkgs.makeFontsConf {
    fontDirectories = [ pkgs.dejavu_fonts pkgs.liberation_ttf ];
  };

  # Shared dynamic libraries for nix-ld (GitHub Actions /__e/node*, npm native addons, etc.).
  baseLdLibs = with pkgs; [
    stdenv.cc.cc.lib
    zlib
    openssl.out
    libgcc.lib
  ];

  # Browser packages + wrapper for Playwright / Chromium / ChromeDriver.
  browserPackages = with pkgs; [
    chromiumCi
    chromedriver
    dbus
    fontconfig
    dejavu_fonts
    liberation_ttf
  ];

  # Libraries already in the Chromium closure, exposed to nix-ld so npm-downloaded Electron /
  # Playwright / sharp binaries run inside the container with zero extra image bytes.
  browserLdLibs = with pkgs; [
    glib.out
    nss
    nspr
    atk
    at-spi2-atk
    cups.lib
    dbus.lib
    libdrm
    gtk3
    pango.out
    cairo
    alsa-lib
    libgbm
    libxkbcommon
    expat
    libx11
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxrandr
    libxcb
  ];

  browserEnv = [
    "BROWSER_PATH=/bin/chromium"
    "CHROME_BIN=/bin/chromium"
    "CHROME_PATH=/bin/chromium"
    "CHROMEWEBDRIVER=${pkgs.chromedriver}/bin"
    "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1"
    "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/bin/chromium"
    "FONTCONFIG_FILE=${fontconfigEtc}"
  ];

  mkCiImage = { name, packages, extraEnv ? [ ], extraLdLibs ? [ ], extraSetup ? "" }:
    let
      ldPath = lib.makeLibraryPath (baseLdLibs ++ extraLdLibs);
      envList = [
        "PATH=/bin:/usr/bin"
        "HOME=/home/runner"
        "USER=runner"
        "DCL_CI_IMAGE=1"
        "SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt"
        "NIX_SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt"
        "LOCALE_ARCHIVE=${locales}/lib/locale/locale-archive"
        "LANG=C.UTF-8"
        "LC_ALL=C.UTF-8"
        "TZDIR=${pkgs.tzdata}/share/zoneinfo"
        "NIX_LD=${pkgs.glibc}/lib/ld-linux-x86-64.so.2"
        "NIX_LD_LIBRARY_PATH=${ldPath}"
        "PNPM=pnpm"
        "pnpm_config_store_dir=/home/runner/.pnpm-store"
        "pnpm_config_prefer_offline=true"
        "pnpm_config_manage_package_manager_versions=false"
      ] ++ extraEnv;
      args = {
        inherit name;
        tag = "nix";
        contents = basePackages ++ packages ++ [ accounts ];
        maxLayers = 120;
        extraCommands = ''
          mkdir -p usr/bin lib lib64 tmp var/tmp root home/runner etc/ssl/certs run/current-system/sw/share/nix-ld/lib
          chmod 1777 tmp var/tmp
          ln -sf /bin/bash usr/bin/bash
          ln -sf /bin/env usr/bin/env
          ln -sf /bin/sh usr/bin/sh
          if [ -e bin/chromium ] && [ ! -e bin/google-chrome ]; then
            ln -sf chromium bin/google-chrome
          fi
          ln -sf ${pkgs.nix-ld}/libexec/nix-ld lib64/ld-linux-x86-64.so.2
          ln -sf ${pkgs.nix-ld}/libexec/nix-ld lib/ld-linux-x86-64.so.2
          ln -sf ${pkgs.glibc}/lib/ld-linux-x86-64.so.2 run/current-system/sw/share/nix-ld/lib/ld.so
          ln -sf ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt etc/ssl/certs/ca-certificates.crt
          ${extraSetup}
        '';
        fakeRootCommands = ''
          chown -R 1001:1001 home/runner
        '';
        config = {
          User = "1001:1001";
          WorkingDir = "/home/runner";
          Env = envList;
          Cmd = [ "/bin/bash" ];
          Labels = {
            "org.opencontainers.image.source" = "https://github.com/decentraland/dcl-one";
            "org.opencontainers.image.licenses" = "AGPL-3.0";
          };
        };
      };
    in {
      image = pkgs.dockerTools.buildLayeredImage args;
      stream = pkgs.dockerTools.streamLayeredImage args;
    };

  # Catalyst Rust toolchain (1.99.1 minimal + clippy + rustfmt — no rust-docs bloat).
  toolchainToml = (builtins.fromTOML (builtins.readFile ../../services/catalyst/rust-toolchain.toml)).toolchain;
  rustStable = pkgs.rust-bin.fromRustupToolchain (toolchainToml // {
    profile = "minimal";
    components = [ "clippy" "rustfmt" ];
  });

  # Fast nightly toolchain with Cranelift codegen backend for dev/test builds (~2x faster than LLVM).
  rustCranelift = pkgs.rust-bin.nightly."2026-10-18".minimal.override {
    extensions = [ "rustc-codegen-cranelift-preview" ];
  };

  # Bevy Explorer WASM nightly toolchain (minimal + wasm32 + rust-src).
  rustWasm = pkgs.rust-bin.nightly."2026-04-15".minimal.override {
    targets = [ "wasm32-unknown-unknown" ];
    extensions = [ "rust-src" ];
  };

  # Pre-vendored Catalyst crates + lockfile digest (activated automatically when Cargo.lock matches).
  catalystLockSha = builtins.hashFile "sha256" ../../services/catalyst/Cargo.lock;
  catalystVendorLayer = pkgs.runCommand "ci-catalyst-cargo-vendor" { } ''
    mkdir -p "$out/opt"
    ln -s "${catalystVendorDir}" "$out/opt/cargo-vendor"
    printf '%s\n' "${catalystLockSha}" > "$out/opt/cargo-vendor.lock.sha256"
  '';

  # 1. Web / UI / Creator Hub / Structure / Guards image (with writable pre-filled pnpm store + gcc for node-gyp).
  web = mkCiImage {
    name = "dcl-one-ci-web";
    packages = [
      pkgs.nodejs_24
      pnpm24
      corepackShim
      pkgs.stdenv.cc
      pkgs.protobuf
      pkgs.taplo
    ] ++ browserPackages;
    extraSetup = ''
      mkdir -p home/runner/.pnpm-store
      cp -r --no-preserve=mode,ownership ${pnpmStoreWeb}/home/runner/.pnpm-store/. home/runner/.pnpm-store/
    '';
    extraLdLibs = browserLdLibs;
    extraEnv = browserEnv;
  };

  # 2. Catalyst Rust + Cranelift + Pre-vendored crates + PostgreSQL + NATS + Smoke + Tooling image.
  rustPkgConfig = lib.makeSearchPath "lib/pkgconfig" [
    pkgs.openssl.dev
    pkgs.libarchive.dev
  ];
  rust = mkCiImage {
    name = "dcl-one-ci-rust";
    packages = [
      rustStable
      pkgs.mold
      pkgs.sccache
      pkgs.cargo-machete
      pkgs.stdenv.cc
      pkgs.binutils
      pkgs.clang
      pkgs.pkg-config
      pkgs.cmake
      pkgs.protobuf
      pkgs.openssl
      pkgs.openssl.dev
      pkgs.libarchive
      pkgs.postgresql_18
      pkgs.process-compose
      pkgs.nats-server
      pkgs.livekit
      pkgs.livekit-ingress
      pkgs.valkey
      pkgs.ffmpeg-headless
      pkgs.nodejs_24
      pnpm24
      corepackShim
      foundationDev
      catalystVendorLayer
    ];
    extraSetup = ''
      mkdir -p opt
      ln -sf ${rustCranelift} opt/rust-cranelift
    '';
    extraEnv = [
      "LIBCLANG_PATH=${pkgs.llvmPackages.libclang.lib}/lib"
      "OPENSSL_NO_VENDOR=1"
      "OPENSSL_DIR=${pkgs.openssl.dev}"
      "OPENSSL_LIB_DIR=${pkgs.openssl.out}/lib"
      "OPENSSL_INCLUDE_DIR=${pkgs.openssl.dev}/include"
      "PKG_CONFIG_PATH=${rustPkgConfig}"
      "CATALYST_RUSTY_V8_ARCHIVE=${catalystV8}"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=${pkgs.clang}/bin/clang"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS=-C link-arg=-fuse-ld=${pkgs.mold}/bin/mold"
    ];
  };

  # 3. Complete Bevy Explorer Native + WASM + Cranelift image (all Linux deps, clang 21, V8, CEF, Vulkan, WASM).
  bevyDevOutputs = map (p: lib.getDev p) native.libraries;
  bevyLibOutputs = map (p: lib.getLib p) native.libraries;
  bevyPkgConfig = lib.makeSearchPath "lib/pkgconfig" bevyDevOutputs
    + ":" + lib.makeSearchPath "share/pkgconfig" bevyDevOutputs;
  bevy = mkCiImage {
    name = "dcl-one-ci-bevy";
    packages = [
      rustStable
      pkgs.mold
      pkgs.sccache
      pkgs.wasm-pack
      pkgs.wasm-bindgen-cli_0_2_114
      pkgs.binaryen
      pkgs.just
      pkgs.taplo
      pkgs.llvmPackages_21.clang
      pkgs.binutils
      pkgs.nodejs_24
      pnpm24
      corepackShim
      pkgs.mesa
    ] ++ native.tools ++ native.libraries ++ bevyDevOutputs ++ browserPackages;
    extraLdLibs = bevyLibOutputs ++ browserLdLibs ++ [
      pkgs.mesa
      pkgs.vulkan-loader
      pkgs.wayland
      native.cef
    ];
    extraSetup = ''
      mkdir -p opt
      ln -sf ${rustWasm} opt/rust-wasm
      ln -sf ${rustCranelift} opt/rust-cranelift
    '';
    extraEnv = browserEnv ++ [
      "CC=${pkgs.llvmPackages_21.clang}/bin/clang"
      "CXX=${pkgs.llvmPackages_21.clang}/bin/clang++"
      "LIBCLANG_PATH=${pkgs.llvmPackages_21.libclang.lib}/lib"
      "PKG_CONFIG_PATH=${bevyPkgConfig}"
      "CEF_PATH=${native.cef}"
      "RUSTY_V8_ARCHIVE=${native.v8}"
      "VK_ICD_FILENAMES=${pkgs.mesa}/share/vulkan/icd.d/lvp_icd.x86_64.json"
      "WASM_PACK_MODE=no-install"
      "BEVY_WASM_TOOLCHAIN=/opt/rust-wasm/bin"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=${pkgs.llvmPackages_21.clang}/bin/clang"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS=-C link-arg=-fuse-ld=${pkgs.mold}/bin/mold"
      "LD_LIBRARY_PATH=${native.cef}:${lib.makeLibraryPath [ pkgs.vulkan-loader pkgs.libGL pkgs.alsa-lib pkgs.udev pkgs.libx11 pkgs.libxext pkgs.libxrandr pkgs.libxcursor pkgs.libxi pkgs.libxkbcommon pkgs.wayland ]}"
    ];
  };
in {
  ci-image-web = web.image;
  ci-image-web-stream = web.stream;
  ci-image-rust = rust.image;
  ci-image-rust-stream = rust.stream;
  ci-image-bevy = bevy.image;
  ci-image-bevy-stream = bevy.stream;
}
