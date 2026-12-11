# Home Manager module for the nothing-x Noctalia plugin.
#
# It does three things:
#   1. adds this flake as a Noctalia plugin source;
#   2. puts python3 and bluez on Noctalia's PATH (the daemon and bluetoothctl);
#   3. optionally copies proprietary Ndot / Nothing Type fonts into the plugin
#      tree, because those faces are not redistributable with this repo.
#
# The NixOS side still needs Bluetooth enabled and the buds paired:
#   hardware.bluetooth.enable = true;
#   services.bluetooth.enable = true;

self:
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.programs.nothing-x;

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
        Runtime packages exposed to Noctalia through
        `programs.noctalia.extraPackages`. `python3` runs the daemon and
        `bluez` provides `bluetoothctl` and `sdptool`.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    programs.noctalia.extraPackages = lib.mkAfter cfg.packages;

    programs.noctalia.settings.plugins.enabled = lib.mkAfter [
      "dark_siders/nothing-x"
    ];

    programs.noctalia.settings.plugins.source = lib.mkIf cfg.addSource (
      lib.mkAfter [
        {
          name = "nothing-x";
          kind = "path";
          location = "${pluginSource}";
          enabled = true;
        }
      ]
    );
  };
}
