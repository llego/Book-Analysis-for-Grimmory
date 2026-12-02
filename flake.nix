{
  description = "Development environment for Grimmory Book Analysis Companion";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { nixpkgs, ... }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in
    {
      devShells = forAllSystems (system:
        let
          pkgs = import nixpkgs { inherit system; };
          python = pkgs.python313;
        in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              python
              uv
              pkg-config
              stdenv.cc
            ];

            shellHook = ''
              export UV_PYTHON="${python}/bin/python3.13"
              export UV_PYTHON_DOWNLOADS=never
              export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
              export NLTK_DATA="$PWD/.nltk_data"
              mkdir -p "$NLTK_DATA"
            '';
          };
        });
    };
}
