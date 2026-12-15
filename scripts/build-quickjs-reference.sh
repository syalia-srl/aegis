#!/usr/bin/env bash
# Build the HARNESS-2 reference in a fresh directory outside the checkout.
set -euo pipefail

cd "${1:?Specify an empty directory outside the checkout}"
if [[ -n $(find . -mindepth 1 -maxdepth 1 -print -quit) ]]; then
  echo "The reference directory must be empty." >&2
  exit 1
fi
mkdir npm-home
env -i PATH="$PATH" HOME="$PWD/npm-home" \
  NPM_CONFIG_USERCONFIG=/dev/null NPM_CONFIG_GLOBALCONFIG="$PWD/npm-home/global.npmrc" bash -euo pipefail <<'BUILD'
node --version
npm --version
npm install --ignore-scripts --no-audit --registry=https://registry.npmjs.org \
  --save-exact @jitl/quickjs-wasmfile-release-sync@0.32.0 \
  quickjs-emscripten-core@0.32.0 esbuild@0.25.12
npm audit signatures --registry=https://registry.npmjs.org
node_modules/.bin/esbuild --sourcefile=quickjs-entry.js --bundle --platform=browser \
  --format=esm --outfile=quickjs.mjs <<'JS'
import { newQuickJSWASMModuleFromVariant } from "quickjs-emscripten-core";
import release from "@jitl/quickjs-wasmfile-release-sync";
export const loadQuickJS = () => newQuickJSWASMModuleFromVariant(release);
JS
cp node_modules/@jitl/quickjs-wasmfile-release-sync/dist/emscripten-module.wasm .
cp node_modules/@jitl/quickjs-wasmfile-release-sync/LICENSE LICENSE.wasm
cp node_modules/quickjs-emscripten-core/LICENSE LICENSE.core
cp node_modules/esbuild/LICENSE.md LICENSE.esbuild
BUILD
