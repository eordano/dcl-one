{
  description = "Foundation development environment and production images";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/f9a75f41be3a74eab55d3a7679d34ad6cc0da977";
    rust-overlay = {
      url = "github:oxalica/rust-overlay/42076d1c6a0fb405ed04f9a674e4a8f69de62ba3";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    crane.url = "github:ipetkov/crane/v0.24.0";
  };

  outputs = { self, nixpkgs, rust-overlay, crane, ... }:
    let
      systems = [ "aarch64-darwin" "aarch64-linux" "x86_64-linux" ];
      eachSystem = nixpkgs.lib.genAttrs systems;
      pnpmOverlay = import ./infra/dev/pnpm-overlay.nix;
      rustPackages = system:
        let
          pkgs = import nixpkgs { inherit system; overlays = [ (import rust-overlay) pnpmOverlay ]; };
          rust = pkgs.rust-bin.fromRustupToolchainFile ./services/catalyst/rust-toolchain.toml;
        in { inherit pkgs; craneLib = (crane.mkLib pkgs).overrideToolchain rust; };
      # Three chained layers: third-party crates, Bevy and the crates that use it, the Explorer.
      bevy-explorer = import ./infra/packages/bevy-explorer.nix (rustPackages "x86_64-linux");
    in {
      packages = nixpkgs.lib.genAttrs [ "aarch64-linux" "x86_64-linux" ] (system:
        import ./infra/packages (rustPackages system // {
          revision = self.rev or self.dirtyRev or "unversioned";
        }) // import ./infra/packages/uuav.nix (rustPackages system)) // {
          # The tool environments: the macOS CI legs take ffmpeg from here. `cast-bot` too, for a
          # local node's CAST_BOT_BIN, and the message router for a local node's community chat
          # (not built in CI). The UUAV runtime set builds on macOS as well.
          aarch64-darwin = let
            darwin = rustPackages "aarch64-darwin";
            catalyst = import ./infra/packages/catalyst.nix darwin;
            cast-bot = import ./infra/packages/cast-bot.nix darwin;
          in import ./infra/packages/tools.nix { pkgs = import nixpkgs { system = "aarch64-darwin"; }; } // {
            inherit cast-bot;
            message-router = import ./infra/packages/message-router.nix (darwin // { inherit catalyst cast-bot; });
          } // import ./infra/packages/uuav.nix darwin;
        };

      # `nix build .#bevy-explorer` and `.#bevy-explorer.tests`. An evaluation of the Explorer
      # builds its patched sources, and `nix flake check` evaluates every attribute of
      # `packages` and `checks`, so the Explorer is in neither. The same holds for its avatar
      # renderer and the profile-images image that carries it (`nix build .#image-profile-images`),
      # built for both Linux systems.
      legacyPackages = nixpkgs.lib.genAttrs [ "aarch64-linux" "x86_64-linux" ] (system:
        let
          rust = rustPackages system;
          avatar-render = import ./infra/packages/avatar-render.nix rust;
        in { inherit avatar-render; }
          // import ./infra/containers/profile-images.nix {
            inherit (rust) pkgs;
            inherit avatar-render;
            inherit (self.packages.${system}) catalyst;
            revision = self.rev or self.dirtyRev or "unversioned";
          }
          // nixpkgs.lib.optionalAttrs (system == "x86_64-linux") ({
            inherit bevy-explorer;
            bevy-explorer-deps = bevy-explorer.deps;
            bevy-explorer-bevy = bevy-explorer.bevy;
          } // import ./infra/containers/ci-images.nix {
            inherit (rust) pkgs;
            flakeInputs = [ nixpkgs rust-overlay crane ];
            catalystVendorDir = self.packages.${system}.catalyst.cargoVendorDir;
            catalystCargoArtifacts = self.packages.${system}.catalyst.cargoArtifacts;
            catalystDevDeps = self.packages.${system}.catalyst.devCargoArtifacts;
            bevyVendorDir = bevy-explorer.cargoVendorDir;
            bevySources = bevy-explorer.sources;
            bevyCargoArtifacts = bevy-explorer.bevy;
            bevyWebrtc = bevy-explorer.webrtc;
            sitesPnpmDeps = self.packages.${system}.sites.pnpmDeps;
            uiGalleryPnpmDeps = self.packages.${system}.ui-gallery.pnpmDeps;
            imageTools = self.packages.${system}.image-tools;
          }));

      checks.x86_64-linux.dev-service = import ./infra/dev/service-test {
        pkgs = import nixpkgs { system = "x86_64-linux"; overlays = [ pnpmOverlay ]; };
        devShell = self.devShells.x86_64-linux.default;
        inputs = { inherit nixpkgs rust-overlay crane; };
      };

      devShells = eachSystem (system:
        let
          pkgs = import nixpkgs { inherit system; overlays = [ (import rust-overlay) pnpmOverlay ]; };
          shellPnpm = pkgs.pnpm-fleet.override { pnpm_12 = pkgs.pnpm_12.override { nodejs-slim = pkgs.nodejs-slim_26; }; };
          rust = pkgs.rust-bin.fromRustupToolchainFile ./services/catalyst/rust-toolchain.toml;
          dev = pkgs.writeShellScriptBin "foundation-dev" ''
            exec python3 "''${FOUNDATION_DEV_ROOT:?Enter nix develop first}/tooling/dev.py" "$@"
          '';
          environment = {
            buildInputs = [ pkgs.openssl ] ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isDarwin [ pkgs.libiconv ];
            LIBCLANG_PATH = "${pkgs.llvmPackages.libclang.lib}/lib";
            OPENSSL_NO_VENDOR = "1";
            shellHook = builtins.readFile ./infra/dev/shell-hook.sh;
          } // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
            # The prebuilt V8 the image build links (infra/packages/catalyst.nix), so a dev
            # build neither downloads it nor trusts a restored target cache to still hold it.
            # Catalyst's entry points (Makefile, tooling/dev-test.sh, tooling/dev.py,
            # tooling/ci-local.py, tooling/dev-regressions.py, tooling/catalyst-smoke-cache.py,
            # tooling/capture-social-schema-v2.cjs) pass it on as RUSTY_V8_ARCHIVE; exported
            # shell-wide it would link into any V8 build.
            CATALYST_RUSTY_V8_ARCHIVE = "${pkgs.callPackage ./infra/packages/librusty-v8.nix { }}";
          };
          default = pkgs.mkShell (environment // {
            packages = with pkgs; [
              rust nodejs_26 shellPnpm
              postgresql_18 process-compose watchexec livekit livekit-ingress valkey nats-server bashInteractive
              (python3.withPackages (ps: [ ps.pillow ]))
              gitMinimal git-lfs gh ripgrep libarchive pkg-config cmake clang protobuf curl jq ffmpeg-headless dev
            ];
            LOCALE_ARCHIVE = pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux "${pkgs.glibcLocales}/lib/locale/locale-archive";
          });
          toolchain = (builtins.fromTOML (builtins.readFile ./services/catalyst/rust-toolchain.toml)).toolchain;
          ci = pkgs.mkShell (environment // {
            packages = with pkgs; [
              (rust-bin.fromRustupToolchain (toolchain // { profile = "minimal"; }))
              postgresql_18 process-compose nats-server python3 bashInteractive gitMinimal
              pkg-config cmake clang protobuf dev
            ];
            LOCALE_ARCHIVE = pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux "${
              pkgs.glibcLocales.override { allLocales = false; locales = [ "C.UTF-8/UTF-8" "en_US.UTF-8/UTF-8" ]; }
            }/lib/locale/locale-archive";
          });
          # The scene runtime's QuickJS is C built for wasm32 (`just scene-runtime`, which `just wasm`
          # also runs while it is not built; rendering/bevy-explorer/scene-runtime/build_js_guest.sh).
          # It takes an unwrapped clang, which adds no flags for the host, and llvm-ar.
          wasm32C = {
            CC_wasm32_unknown_unknown = "${pkgs.llvmPackages_21.clang-unwrapped}/bin/clang";
            AR_wasm32_unknown_unknown = "${pkgs.llvmPackages_21.llvm}/bin/llvm-ar";
          };
          # The web explorer's loop, `just wasm` in rendering/bevy-explorer/source: the nightly its
          # justfile pins, and wasm-bindgen at that workspace's Cargo.lock version, so wasm-pack
          # downloads neither it nor wasm-opt. No services: the shell hook is the default shell's.
          # Node 26 has no corepack, so the shell carries pnpm and the justfile reads PNPM. This
          # pnpm must not fetch the version a package.json pins: that binary cannot start on NixOS.
          wasm = pkgs.mkShell (wasm32C // {
            packages = with pkgs; [
              (rust-bin.nightly."2026-04-15".default.override {
                targets = [ "wasm32-unknown-unknown" ];
                extensions = [ "rust-src" ];
              })
              just wasm-pack wasm-bindgen-cli_0_2_114 binaryen nodejs_26 python3 gitMinimal
              shellPnpm
              pkg-config cmake clang protobuf
            ] ++ lib.optionals stdenv.hostPlatform.isLinux [ udev ];
            LIBCLANG_PATH = "${pkgs.llvmPackages.libclang.lib}/lib";
            PNPM = "pnpm";
            pnpm_config_manage_package_manager_versions = "false";
          });
          # The native Explorer's loop, `cargo build` and `just native-debug` in
          # rendering/bevy-explorer/source: the toolchain, the build tools and the libraries of the
          # Nix package (infra/packages/bevy-explorer-native.nix). No services. Linux compiles with
          # the package's clang; on x86_64 the prebuilt V8 and CEF come from the store, so no build
          # script downloads them and `just setup-cef` is not needed. macOS compiles and links with
          # Apple's toolchain (Xcode command line tools), which has the SDK the engine needs.
          native = import ./infra/packages/bevy-explorer-native.nix { inherit pkgs; };
          explorerHook = builtins.readFile ./infra/dev/explorer-shell-hook.sh;
          explorerTools = with pkgs; native.tools ++ [
            rust just python3 gitMinimal nodejs_26 shellPnpm
          ];
          explorerNode = { PNPM = "pnpm"; pnpm_config_manage_package_manager_versions = "false"; };
          explorer =
            if pkgs.stdenv.hostPlatform.isDarwin then pkgs.mkShellNoCC (explorerNode // wasm32C // {
              packages = explorerTools;
              buildInputs = [ pkgs.ffmpeg_6-headless ];
              shellHook = explorerHook;
            })
            else (pkgs.mkShell.override { inherit (native) stdenv; }) (explorerNode // wasm32C // {
              packages = explorerTools ++ [ pkgs.rustPlatform.bindgenHook ];
              buildInputs = native.libraries;
              # What the client loads at run time and no binary names: the window system, Vulkan, audio.
              EXPLORER_RUNTIME_LIBRARIES = pkgs.lib.makeLibraryPath (with pkgs; [
                vulkan-loader libxkbcommon wayland libx11 libxcursor libxi libxrandr libGL alsa-lib udev
              ]);
              shellHook = explorerHook;
            } // pkgs.lib.optionalAttrs (system == "x86_64-linux") {
              RUSTY_V8_ARCHIVE = "${native.v8}";
              CEF_PATH = "${native.cef}";
            });
        in {
          inherit default ci wasm explorer;
          # foundation-dev desktop: the Tauri shell (apps/desktop). Linux needs
          # WebKitGTK; libsoup gets TLS from glib-networking.
          desktop = default.overrideAttrs (old: {
            buildInputs = old.buildInputs ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux
              (with pkgs; [ gtk3 webkitgtk_4_1 libsoup_3 glib-networking ]);
            GIO_EXTRA_MODULES = pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux
              "${pkgs.glib-networking}/lib/gio/modules";
            WEBKIT_DISABLE_DMABUF_RENDERER = "1";
            FOUNDATION_DEV_DESKTOP_SHELL = "1";
          });
        });
    };
}
