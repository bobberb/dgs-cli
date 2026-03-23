{
  description = "D-Link DGS-1100 switch manager";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f {
        pkgs = nixpkgs.legacyPackages.${system};
      });
      python = pkgs: pkgs.python3.withPackages (ps: with ps; [ selenium textual ]);
    in
    {
      packages = forAllSystems ({ pkgs }: rec {
        default = pkgs.stdenvNoCC.mkDerivation {
          pname = "dgs-cli";
          version = "1.0.0";
          src = ./.;
          nativeBuildInputs = [ pkgs.makeWrapper ];
          installPhase = ''
            mkdir -p $out/lib/dgs-cli $out/bin
            cp dgs-cli.py tui.py $out/lib/dgs-cli/
            makeWrapper ${python pkgs}/bin/python3 $out/bin/dgs-cli \
              --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.chromedriver pkgs.chromium ]} \
              --add-flags "$out/lib/dgs-cli/dgs-cli.py"
            makeWrapper ${python pkgs}/bin/python3 $out/bin/dgs-tui \
              --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.chromedriver pkgs.chromium ]} \
              --add-flags "$out/lib/dgs-cli/tui.py"
          '';
        };
      });

      devShells = forAllSystems ({ pkgs }: {
        default = pkgs.mkShell {
          packages = [
            (python pkgs)
            pkgs.chromedriver
            pkgs.chromium
            pkgs.python3Packages.pytest
          ];
        };
      });
    };
}
