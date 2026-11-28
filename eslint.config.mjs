import tseslint from "typescript-eslint";

export default tseslint.config(
  {
    ignores: ["**/dist/**", "**/dist-web/**", "**/coverage/**", "**/node_modules/**"],
  },
  ...tseslint.configs.recommended,
);
