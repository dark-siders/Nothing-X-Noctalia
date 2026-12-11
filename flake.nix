{
  description = "nothing-x - CMF / Nothing earbuds control plugin for Noctalia";

  # The plugin has no Nix dependencies of its own: the module uses the
  # nixpkgs/lib already present in the consuming Home Manager evaluation.
  outputs = { self }: {
    homeManagerModules = {
      default = import ./nix/module.nix self;
      nothing-x = import ./nix/module.nix self;
    };
  };
}
