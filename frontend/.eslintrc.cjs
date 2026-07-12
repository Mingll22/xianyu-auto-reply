module.exports = {
  root: true,
  env: { browser: true, es2022: true, node: true },
  parser: '@typescript-eslint/parser',
  parserOptions: { ecmaVersion: 'latest', sourceType: 'module' },
  plugins: ['@typescript-eslint', 'react-hooks', 'react-refresh'],
  extends: ['eslint:recommended'],
  ignorePatterns: ['dist/', 'node_modules/'],
  rules: {
    // TypeScript's compiler is the existing strict unused-symbol gate. The
    // base ESLint rule mistakes interface and declaration parameters for
    // runtime values, so keep it disabled until a TS-aware cleanup pass.
    'no-unused-vars': 'off',
    // TypeScript overload signatures are valid but the base rule treats their
    // declarations as duplicate runtime functions.
    'no-redeclare': 'off',
    'no-extra-semi': 'off',
    'no-empty': 'off',
    // These two reports have a large pre-existing backlog. They remain
    // intentionally disabled in the baseline rather than masking the core
    // JavaScript correctness rules from eslint:recommended.
    'react-hooks/exhaustive-deps': 'off',
    'react-refresh/only-export-components': 'off',
  },
  overrides: [
    {
      files: ['src/**/*.ts', 'src/**/*.tsx'],
      rules: {
        'no-undef': 'off',
      },
    },
  ],
}
