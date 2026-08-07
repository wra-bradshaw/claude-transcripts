{
  description = "ccindex - publish an index of your Claude Code web sessions";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            python313
            uv
            # deploy targets - all optional, pick whichever host you use
            nodejs_22 # provides npx for `wrangler` / `vercel` / `netlify`
            awscli2 # for `ccindex deploy s3`
          ];

          env = {
            # keep uv from trying to download its own interpreter
            UV_PYTHON = "${pkgs.python313}/bin/python3.13";
            UV_PYTHON_DOWNLOADS = "never";
          };

          shellHook = ''
            echo "ccindex dev shell"
            echo "  uv sync         install deps into .venv"
            echo "  uv run ccindex  run the CLI"
          '';
        };
      });
}
