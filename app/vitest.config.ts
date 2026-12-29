import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

// Without require() of ES modules, jsdom can't load: the dom specs never start
// and the rest still pass. "engines" in package.json starts where Node has it.
if (!process.features.require_module) {
  throw new Error(`Node ${process.version} is too old to run the tests. Use the version in .nvmrc: nvm install`)
}

// Two kinds of test:
// - unit: plain TypeScript logic, in node.
// - dom: components and composables, in jsdom, mounted with @vue/test-utils.
//   Fake the server with src/__tests__/fakeScoringApi.ts.
const DOM_TESTS = ['src/components/__tests__/**/*.spec.ts', 'src/composables/__tests__/**/*.spec.ts']

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: 'unit',
          include: ['src/**/__tests__/**/*.spec.ts'],
          exclude: DOM_TESTS,
          environment: 'node',
        },
      },
      {
        extends: true,
        test: {
          name: 'dom',
          include: DOM_TESTS,
          environment: 'jsdom',
        },
      },
    ],
  },
})
