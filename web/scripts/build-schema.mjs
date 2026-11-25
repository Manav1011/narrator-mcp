// Precompiles the Vega-Lite schema check, because the page's CSP forbids eval.
import { readFileSync, writeFileSync } from 'node:fs'
import Ajv from 'ajv'
import standalone from 'ajv/dist/standalone/index.js'

const schema = JSON.parse(readFileSync('node_modules/vega-lite/build/vega-lite-schema.json', 'utf8'))
const ajv = new Ajv({ strict: false, validateFormats: false, allErrors: false, code: { source: true, esm: true } })
const code = (standalone.default ?? standalone)(ajv, ajv.compile(schema))
// standalone ESM output still emits require() for ajv's runtime helpers
const imports = []
const out = code.replace(/require\("(ajv\/dist\/runtime\/[^"]+)"\)\.default/g, (_, path) => {
  const name = `rt${imports.length}`
  imports.push(`import ${name}Mod from "${path}.js"\nconst ${name} = ${name}Mod.default ?? ${name}Mod`)
  return name
})
if (out.includes('require(')) throw new Error('unhandled require() in generated validator')
writeFileSync('src/render/vl-schema.gen.js', imports.join('\n') + '\n' + out)
