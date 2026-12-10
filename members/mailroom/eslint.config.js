// Plain JS, not TypeScript: ESLint runs under Node, and a TS config would pull in `jiti` to load
// it. Node-runtime tooling stays on standard APIs here.
//
// `typescript` is pinned to 6.x in package.json on purpose. typescript-eslint 8.x refuses TS 7
// outright — "typescript-eslint does not support TS 7.0" — which turns every type-aware rule off,
// `no-floating-promises` included. Node runs the TypeScript directly and `tsc` is only ever a
// typechecker here, so nothing is lost by staying on 6 until typescript-eslint catches up.
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig(
  globalIgnores(["node_modules/", "queue/", "data/"]),
  tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        projectService: { allowDefaultProject: ["eslint.config.js"] },
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      // An unawaited promise in a service that deletes a queue entry on success is silent data
      // loss. This is the rule the whole type-aware setup exists for.
      "@typescript-eslint/no-floating-promises": "error",

      // `const { reason: _dropped, ...olderBuild } = entry` is how the version-skew tests express
      // "a build that did not have this field yet". Allow the discard, keep the rule otherwise.
      "@typescript-eslint/no-unused-vars": [
        "error",
        {
          argsIgnorePattern: "^_",
          varsIgnorePattern: "^_",
          caughtErrorsIgnorePattern: "^_",
          ignoreRestSiblings: true,
        },
      ],
    },
  },
);
