# Home Manager module for the nothing-x Noctalia plugin.
#
# It does three things:
#   1. adds this flake as a Noctalia plugin source (when Noctalia's own Home
#      Manager module manages the config);
#   2. puts python3 and bluez on the PATH (the daemon and bluetoothctl) either
#      through programs.noctalia.extraPackages or home.packages;
#   3. optionally copies proprietary Ndot / Nothing Type fonts into the plugin
#      tree, because those faces are not redistributable with this repo.
#
# Import it from Home Manager, not from the NixOS module list; importing it at
# the NixOS level only declares the options and emits a warning.
#
# The NixOS side still needs Bluetooth enabled and the buds paired:
#   hardware.bluetooth.enable = true;
#   services.bluetooth.enable = true;

self:
{
  config,
  lib,
  options,
  pkgs,
  ...
}:

let
  cfg = config.programs.nothing-x;

  # Noctalia support comes in two flavours: the plugin-friendly module shipped
  # with Noctalia (has `extraPackages` and `settings`) and the upstream
  # Home Manager module (has `settings` only). Check the individual options so
  # neither of them aborts the build.
  hasNoctalia = (options ? programs) && (options.programs ? noctalia);
  hasNoctaliaSettings = hasNoctalia && (options.programs.noctalia ? settings);
  hasNoctaliaExtra = hasNoctalia && (options.programs.noctalia ? extraPackages);

  # `home.username` only exists inside a Home Manager evaluation; a NixOS eval
  # that imports this file declares `home.packages` but never applies it.
  hasHomeManager = (options ? home) && (options.home ? username);

  # A plugin source points at a directory whose child is the plugin folder.
  # Without extra fonts the flake checkout is already valid; with fonts we
  # build a small tree that keeps the same layout.
  pluginSource =
    if cfg.fonts == { } then
      cfg.source
    else
      pkgs.runCommand "nothing-x-plugin-source" { } ''
        mkdir -p $out/nothing-x/assets/fonts
        cp -r ${cfg.source}/nothing-x/. $out/nothing-x/
        ${lib.concatStringsSep "\n" (
          lib.mapAttrsToList (name: path: "cp ${path} $out/nothing-x/assets/fonts/${name}") cfg.fonts
        )}
      '';
in
{
  options.programs.nothing-x = {
    enable = lib.mkEnableOption "nothing-x, the CMF / Nothing earbuds plugin for Noctalia";

    addSource = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Add this flake to `programs.noctalia.settings.plugins.source`.
        Disable it when the plugin source is managed somewhere else, for
        example from the Noctalia settings window.
      '';
    };

    source = lib.mkOption {
      type = lib.types.either lib.types.path lib.types.str;
      default = "${self}";
      defaultText = lib.literalExpression "the nothing-x flake source";
      description = ''
        Checkout of this repository. The module looks for the plugin in
        `<source>/nothing-x`.
      '';
    };

    fonts = lib.mkOption {
      type = lib.types.attrsOf lib.types.path;
      default = { };
      example = {
        "Ndot55.ttf" = ./fonts/Ndot55.ttf;
        "Ndot57.ttf" = ./fonts/Ndot57.ttf;
        "NothingType.ttf" = ./fonts/NothingType.ttf;
      };
      description = ''
        Extra font files copied into `assets/fonts` of the plugin. Ndot 55/57
        and Nothing Type are proprietary and are not shipped with this repo;
        point these at files you own. Doto is bundled and needs no entry here.
      '';
    };

    packages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = with pkgs; [
        python3
        bluez
      ];
      description = ''
        Runtime packages Noctalia needs. They go into
        `programs.noctalia.extraPackages` when that option exists and into
        `home.packages` otherwise. `python3` runs the daemon and `bluez`
        provides `bluetoothctl` and `sdptool`.
      '';
    };
  };

  config = lib.mkIf cfg.enable (lib.mkMerge [
    # The module is a Home Manager module; importing it from a NixOS module list
    # declares the options but never applies them. Say so instead of silently
    # installing nothing. Conditions here only read `options`, never `config`:
    # forcing `cfg` while building this attribute would recurse.
    (lib.optionalAttrs (!hasHomeManager) {
      warnings = [
        ''
          programs.nothing-x: this is a Home Manager module but `home.username` is not
          defined, so it was imported into a plain NixOS evaluation and will not do
          anything. Import it from Home Manager instead:

            home-manager.sharedModules = [ inputs.nothing-x.homeManagerModules.default ];

          or in home.nix:

            imports = [ inputs.nothing-x.homeManagerModules.default ];
        ''
      ];
    })

    # Runtime dependencies: Noctalia's own module wraps the binary with them,
    # everything else gets them through the user profile.
    (lib.optionalAttrs (hasHomeManager && hasNoctaliaExtra) {
      programs.noctalia.extraPackages = lib.mkAfter cfg.packages;
    })
    (lib.optionalAttrs (hasHomeManager && !hasNoctaliaExtra) {
      home.packages = cfg.packages;
    })

    # Declarative source registration. Upstream Home Manager ships a Noctalia
    # module too, but without `extraPackages`; both provide `settings`.
    (lib.optionalAttrs (hasHomeManager && hasNoctaliaSettings) {
      programs.noctalia.settings.plugins.enabled = lib.mkIf config.programs.noctalia.enable (
        lib.mkAfter [ "dark_siders/nothing-x" ]
      );

      programs.noctalia.settings.plugins.source = lib.mkIf (
        config.programs.noctalia.enable && cfg.addSource
      ) (
        lib.mkAfter [
          {
            name = "nothing-x";
            kind = "path";
            location = "${pluginSource}";
            enabled = true;
          }
        ]
      );
    })

    # Noctalia not managed by its Home Manager module (disabled there, or the
    # option does not exist): the source has to be added by hand.
    (lib.mkIf (hasHomeManager && (!hasNoctaliaSettings || !config.programs.noctalia.enable) && cfg.addSource) {
      warnings = [
        (
          ''
            programs.nothing-x: the Noctalia Home Manager module is not managing
            Noctalia's config, so the plugin source and the enabled flag were not
            written. Add the source manually in Noctalia's settings.toml:

              [plugins]
              enabled = [ "dark_siders/nothing-x" ]

              [[plugins.source]]
              name = "nothing-x"
              kind = "path"
              enabled = true

            and set its location to the directory where this repository is
            checked out.

            Or enable programs.noctalia (and, for automatic PATH wiring, use
            noctalia.homeModules.default) and let the module do it.
          ''
          + lib.optionalString (cfg.fonts != { }) ''
            fonts are only copied into the source tree that this module registers;
            with a hand-written plugin source, drop the files into
            nothing-x/assets/fonts in that checkout instead.
          ''
        )
      ];
    })
  ]);
}
