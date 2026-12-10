import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import reactHooks from 'eslint-plugin-react-hooks'
import jsxA11y from 'eslint-plugin-jsx-a11y'

export default tseslint.config(
  { ignores: ['dist', 'node_modules', 'src/api.gen.ts'] },
  js.configs.recommended,
  ...tseslint.configs.strict,
  reactHooks.configs.flat['recommended-latest'],
  jsxA11y.flatConfigs.recommended,
  // Every clip plays beside its own words (the card, the transcript line): the text on
  // screen is the caption, and a WebVTT track per clip would repeat it.
  { rules: { 'jsx-a11y/media-has-caption': 'off' } },
)
