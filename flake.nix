{
  description = "Application packaged using nixpkgs";

  inputs = {
    flake-utils.url = "github:numtide/flake-utils";
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        pyproject = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).tool.poetry;
      in
      {
        packages = {
          myapp = pkgs.python3Packages.buildPythonApplication {
            pname = pyproject.name;
            version = pyproject.version;
            pyproject = true;
            src = self;
            build-system = [ pkgs.python3Packages.poetry-core ];
            dependencies = with pkgs.python3Packages; [ aiosmtpd html2text pyyaml requests ];
            # nixpkgs may lag behind the versions in pyproject.toml
            pythonRelaxDeps = true;
            nativeCheckInputs = [ pkgs.python3Packages.unittestCheckHook ];
            unittestFlags = [ "-s" "tests" ];
          };
          default = self.packages.${system}.myapp;
        };

        devShells.default = pkgs.mkShell {
          inputsFrom = [ self.packages.${system}.myapp ];
          packages = [ pkgs.poetry ];
        };
      });
}
