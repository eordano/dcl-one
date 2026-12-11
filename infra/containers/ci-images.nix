# Pre-baked CI container images built directly from the flake's pinned nixpkgs and rust-overlay.
# Eliminates per-job install-nix, cache-nix-action, apt-get, rustup, sccache, clang, protoc,
# wasm-bindgen, CEF, browser, pnpm store and crates.io downloads in GitHub Actions.
#
# Each image includes:
# - Pre-warmed, live single-user Nix store + registered /nix/var/nix/db/db.sqlite + locked flake inputs
# - nix-ld at /lib64/ld-linux-x86-64.so.2 so GitHub's /__e/node24 and npm native addons work cleanly
# - Git LFS filter configured in /etc/gitconfig so `git lfs pull` materializes files out of the box
# - Chromium wrapped with --no-sandbox --disable-dev-shm-usage for unprivileged Docker runners
# - Pre-filled writable pnpm content-addressed store (/home/runner/.pnpm-store) in web image
# - Crane pre-compiled Catalyst (release + dev) and Bevy Explorer deps + mold + sccache
{ pkgs, flakeInputs, catalystVendorDir, catalystCargoArtifacts, catalystDevDeps, bevyVendorDir, bevySources, bevyCargoArtifacts, bevyWebrtc, sitesPnpmDeps, uiGalleryPnpmDeps, imageTools }:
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

  pnpmStoreWeb = mkPnpmStore "web" [ sitesPnpmDeps uiGalleryPnpmDeps ];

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
    nix
    nix-ld
  ];

  # Accounts matching GitHub-hosted Ubuntu's `runner` (UID 1001), system gitconfig with LFS filters,
  # and single-user Nix config so `nix build` / `nix eval` reuse the pre-warmed /nix/store out of the box.
  accounts = pkgs.runCommand "ci-container-accounts" { } ''
    mkdir -p "$out/etc/nix" "$out/etc/fonts/conf.d"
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
    cat > "$out/etc/nix/nix.conf" <<'EOF'
experimental-features = nix-command flakes
sandbox = false
filter-syscalls = false
build-users-group =
substituters = https://cache.nixos.org
trusted-public-keys = cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY=
EOF
    for f in ${pkgs.fontconfig.out}/etc/fonts/conf.d/*.conf; do
      ln -sf "$f" "$out/etc/fonts/conf.d/$(basename "$f")"
    done
    cat > "$out/etc/fonts/conf.d/00-ci-sans.conf" <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <match target="font">
    <edit name="antialias" mode="assign"><bool>true</bool></edit>
    <edit name="hinting" mode="assign"><bool>true</bool></edit>
    <edit name="hintstyle" mode="assign"><const>hintslight</const></edit>
  </match>
  <alias>
    <family>sans-serif</family>
    <prefer><family>Liberation Sans</family></prefer>
  </alias>
  <alias>
    <family>serif</family>
    <prefer><family>Liberation Serif</family></prefer>
  </alias>
  <alias>
    <family>monospace</family>
    <prefer><family>Liberation Mono</family></prefer>
  </alias>
</fontconfig>
EOF
  '';

  # Fontconfig configuration for headless Chromium / Playwright rendering.
  # Liberation matches Arial/Times/Courier metrics (Ubuntu default); Inter matches the UI library.
  # Avoid DejaVu Sans (significantly wider than Arial/Inter, causing tight-width browser test overflows).
  fontconfigEtc = pkgs.makeFontsConf {
    fontDirectories = [ pkgs.liberation_ttf pkgs.inter ];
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
    liberation_ttf
    inter
  ];

  # Libraries already in the Chromium closure (+ Electron's libudev/X11/GPU deps), exposed to nix-ld
  # so npm-downloaded Electron / Playwright / sharp binaries run inside the container natively.
  browserLdLibs = with pkgs; [
    glib.out
    nss
    nspr
    atk
    at-spi2-atk
    cups.lib
    dbus.lib
    udev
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
    libxcursor
    libxdamage
    libxext
    libxfixes
    libxi
    libxrandr
    libxshmfence
    libxcb
    mesa
    wayland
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

  mkCiImage = { name, packages, nixPrewarm ? [ ], extraEnv ? [ ], extraLdLibs ? [ ], extraSetup ? "" }:
    let
      ldPath = lib.makeLibraryPath (baseLdLibs ++ extraLdLibs);
      # Pin pre-warmed store paths (flake inputs, stdenv, pnpmDeps, toolchains, vendored crates)
      # into /nix/store and register the full container closure in /nix/var/nix/db/db.sqlite.
      prewarmList = flakeInputs ++ nixPrewarm;
      nixPrewarmRoots = pkgs.runCommand "ci-nix-prewarm-${name}" { } ''
        mkdir -p "$out/nix/var/nix/gcroots/ci"
        ${lib.concatImapStringsSep "\n" (i: p: ''ln -s "${p}" "$out/nix/var/nix/gcroots/ci/root-${toString i}"'') prewarmList}
      '';
      allContents = basePackages ++ packages ++ [ accounts nixPrewarmRoots ];
      nixClosure = pkgs.closureInfo {
        rootPaths = allContents ++ [ locales pkgs.tzdata pkgs.glibc pkgs.cacert pkgs.nix-ld ] ++ extraLdLibs ++ prewarmList;
      };
      envList = [
        "PATH=/bin:/usr/bin"
        "HOME=/home/runner"
        "USER=runner"
        "DCL_CI_IMAGE=1"
        "NIX_REMOTE=local"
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
        contents = allContents;
        maxLayers = 120;
        extraCommands = ''
          mkdir -p usr/bin lib lib64 tmp var/tmp root home/runner etc/ssl/certs run/current-system/sw/share/nix-ld/lib
          mkdir -p nix/store nix/var/nix/db nix/var/nix/profiles nix/var/nix/gcroots/auto nix/var/log/nix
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
          NIX_CONF_DIR=/dev/null NIX_STATE_DIR="$PWD/nix/var/nix" NIX_LOG_DIR="$PWD/nix/var/log/nix" NIX_STORE_DIR="/nix/store" NIX_REMOTE=local ${pkgs.nix}/bin/nix-store --init
          NIX_CONF_DIR=/dev/null NIX_STATE_DIR="$PWD/nix/var/nix" NIX_LOG_DIR="$PWD/nix/var/log/nix" NIX_STORE_DIR="/nix/store" NIX_REMOTE=local ${pkgs.nix}/bin/nix-store --load-db < ${nixClosure}/registration
          ${extraSetup}
        '';
        fakeRootCommands = ''
          chown -hR 1001:1001 home/runner nix/var/nix nix/var/log/nix
          chown 1001:1001 nix/store
          chmod 0775 nix/store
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

  # 1. Web / UI / Creator Hub / Structure / Guards image (with writable pre-filled pnpm store, gcc, pre-warmed Nix store).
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
    nixPrewarm = [
      pkgs.stdenv
      pkgs.pnpmConfigHook
      pkgs.nodejs-slim_24
      uiGalleryPnpmDeps
    ];
    extraSetup = ''
      mkdir -p home/runner/.pnpm-store
      cp -r --no-preserve=mode,ownership ${pnpmStoreWeb}/home/runner/.pnpm-store/. home/runner/.pnpm-store/
    '';
    extraLdLibs = browserLdLibs;
    extraEnv = browserEnv;
  };

  # 2. Catalyst Rust + Crane pre-compiled dev/release deps + Pre-vendored crates + PostgreSQL + NATS + Smoke + Tooling image.
  rustPkgConfig = lib.makeSearchPath "lib/pkgconfig" [
    pkgs.openssl.dev
    pkgs.libarchive.dev
    pkgs.attr.dev
    pkgs.acl.dev
  ];
  rust = mkCiImage {
    name = "dcl-one-ci-rust";
    packages = [
      rustStable
      pkgs.mold
      pkgs.sccache
      pkgs.cargo-machete
      pkgs.cargo-deny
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
    nixPrewarm = [
      pkgs.stdenv
      rustStable
      catalystVendorDir
      catalystCargoArtifacts
      catalystDevDeps
      pkgs.cargo-deny
      imageTools
    ];
    extraSetup = ''
      mkdir -p opt
      ln -sf ${catalystDevDeps} opt/catalyst-dev-deps
    '';
    extraEnv = [
      "AR=ar"
      "CC=gcc"
      "CXX=g++"
      "PKG_CONFIG=pkg-config"
      "SOURCE_DATE_EPOCH=315532800"
      "LIBCLANG_PATH=${pkgs.llvmPackages.libclang.lib}/lib"
      "OPENSSL_NO_VENDOR=1"
      "OPENSSL_DIR=${pkgs.openssl.dev}"
      "OPENSSL_LIB_DIR=${pkgs.openssl.out}/lib"
      "OPENSSL_INCLUDE_DIR=${pkgs.openssl.dev}/include"
      "PKG_CONFIG_PATH=${rustPkgConfig}"
      "CATALYST_RUSTY_V8_ARCHIVE=${catalystV8}"
      "RUSTY_V8_ARCHIVE=${catalystV8}"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=${pkgs.clang}/bin/clang"
      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS=-C link-arg=-fuse-ld=${pkgs.mold}/bin/mold"
    ];
  };

  # 3. Complete Bevy Explorer Native + WASM + Crane pre-compiled Bevy deps image.
  bevyDevOutputs = map (p: lib.getDev p) native.libraries;
  bevyLibOutputs = map (p: lib.getLib p) native.libraries;
  bevyPkgConfig = lib.makeSearchPath "lib/pkgconfig" bevyDevOutputs
    + ":" + lib.makeSearchPath "share/pkgconfig" bevyDevOutputs;
  bevyLockSha = builtins.hashFile "sha256" ../../rendering/bevy-explorer/source/Cargo.lock;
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
    nixPrewarm = [
      pkgs.stdenv
      rustStable
      rustWasm
      bevyVendorDir
      bevySources
      bevyCargoArtifacts
      bevyWebrtc
    ];
    extraLdLibs = bevyLibOutputs ++ browserLdLibs ++ [
      pkgs.mesa
      pkgs.vulkan-loader
      pkgs.wayland
      native.cef
    ];
    extraSetup = ''
      mkdir -p opt
      ln -sf ${rustWasm} opt/rust-wasm
      ln -sf ${bevyVendorDir} opt/bevy-cargo-vendor
      ln -sf ${bevySources} opt/bevy-sources
      ln -sf ${bevyCargoArtifacts} opt/bevy-crane-artifacts
      printf '%s\n' "${bevyLockSha}" > opt/bevy-cargo-vendor.lock.sha256
    '';
    extraEnv = browserEnv ++ [
      "AR=ar"
      "CC=clang"
      "CXX=clang++"
      "PKG_CONFIG=pkg-config"
      "SOURCE_DATE_EPOCH=315532800"
      "LIBCLANG_PATH=${pkgs.llvmPackages_21.libclang.lib}/lib"
      "PKG_CONFIG_PATH=${bevyPkgConfig}"
      "CEF_PATH=${native.cef}"
      "RUSTY_V8_ARCHIVE=${native.v8}"
      "LK_CUSTOM_WEBRTC=${bevyWebrtc}"
      "VK_ICD_FILENAMES=${pkgs.mesa}/share/vulkan/icd.d/lvp_icd.x86_64.json"
      "WASM_PACK_MODE=no-install"
      "BEVY_WASM_TOOLCHAIN=/opt/rust-wasm/bin"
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
