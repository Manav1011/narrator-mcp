import embed from 'vega-embed'
import { loader } from 'vega'
import { expressionInterpreter } from 'vega-interpreter'
import validateSchema from './vl-schema.gen.js'
import { chartConfig, type Mode } from './theme'

type Obj = Record<string, any>
const isObj = (v: unknown): v is Obj => !!v && typeof v === 'object' && !Array.isArray(v)

/** Agents may only use inline data: no URLs, links or images. */
function checkExternal(node: unknown): void {
  if (Array.isArray(node)) return node.forEach(checkExternal)
  if (!isObj(node)) return
  for (const [key, value] of Object.entries(node)) {
    if (key === 'values' || key === 'datasets') continue // user rows may have any column name
    if (key === 'url') throw new Error('"url" is not allowed. Put the data inline in data.values.')
    if (key === 'href') throw new Error('"href" is not allowed in charts.')
    if ((key === 'mark' && (value === 'image' || value?.type === 'image')))
      throw new Error('The image mark is not allowed.')
    checkExternal(value)
  }
}

// Transforms whose output field names cannot be read reliably from the spec.
const OPAQUE = ['pivot', 'lookup', 'regression', 'loess', 'quantile', 'density', 'flatten']

function outputNames(node: unknown, found: string[]) {
  if (Array.isArray(node)) node.forEach((n) => outputNames(n, found))
  else if (isObj(node))
    for (const [key, value] of Object.entries(node)) {
      if (key === 'as') found.push(...[value].flat().filter((v) => typeof v === 'string'))
      else outputNames(value, found)
    }
}

/** Catches the "valid but blank chart" case. Skips whenever fields are unclear. */
function checkFields(spec: Obj, datasets: Obj, inherited: Set<string> | null) {
  let known = inherited
  if ('data' in spec) {
    const rows = spec.data?.values ?? datasets[spec.data?.name]
    known = Array.isArray(rows) && rows.length && rows.every(isObj)
      ? new Set(rows.flatMap((r) => Object.keys(r)))
      : null
  }
  for (const t of spec.transform ?? []) {
    if (!known) break
    if ('filter' in t || 'sample' in t) continue
    const names: string[] = []
    outputNames(t, names)
    if (!names.length || OPAQUE.some((k) => k in t)) known = null
    else known = new Set([...known, ...names])
  }
  if (known)
    for (const [channel, def] of Object.entries(spec.encoding ?? {}))
      for (const d of [def].flat() as Obj[]) {
        if (typeof d?.field !== 'string') continue
        const top = d.field.split(/(?<!\\)[.[]/)[0].replace(/\\/g, '')
        if (!known.has(top) && !known.has(d.field.replace(/\\/g, '')))
          throw new Error(
            `encoding.${channel} uses field "${d.field}", which is not in the data. Available: ${[...known].join(', ')}`,
          )
      }
  for (const layer of spec.layer ?? []) checkFields(layer, datasets, known)
}

/** anyOf schemas report one error per branch: keep the deepest path and merge its allowed values. */
function schemaMessage(errors: NonNullable<typeof validateSchema.errors>) {
  const depth = (p: string) => p.split('/').length
  const deepest = errors.reduce((a, b) => (depth(b.instancePath) > depth(a.instancePath) ? b : a), errors[0])
  const here = errors.filter((e) => e.instancePath === deepest.instancePath)
  const allowed = [...new Set(here.flatMap((e) => [e.params.allowedValue ?? e.params.allowedValues ?? []].flat()))]
  const detail = allowed.length
    ? `has an invalid value. Allowed: ${allowed.slice(0, 40).join(', ')}`
    : `${here[0].message} ${JSON.stringify(here[0].params)}`
  return `${deepest.instancePath || '(top level)'} ${detail}`
}

export function parseChart(source: string): Obj {
  let spec: unknown
  try {
    spec = JSON.parse(source)
  } catch (e) {
    throw new Error(`Invalid JSON: ${(e as Error).message}`)
  }
  if (!isObj(spec)) throw new Error('A chart must be a JSON object.')
  // usermeta can override embed options and config can override the theme
  delete spec.usermeta
  delete spec.config
  delete spec.$schema
  if (!validateSchema(spec)) throw new Error(`Vega-Lite schema: ${schemaMessage(validateSchema.errors ?? [])}`)
  checkExternal(spec)
  checkFields(spec, (spec as Obj).datasets ?? {}, null)
  return spec
}

const blocked = () => Promise.reject(new Error('Loading external resources is disabled.'))

export async function renderChart(el: HTMLElement, source: string, mode: Mode) {
  const spec = parseChart(source)
  const single = 'mark' in spec || 'layer' in spec
  // lines also differ by dash pattern, so colour is not the only clue
  const mark = typeof spec.mark === 'string' ? spec.mark : spec.mark?.type
  const color = spec.encoding?.color
  if (mark === 'line' && color?.field && !spec.encoding.strokeDash && color.type !== 'quantitative')
    spec.encoding.strokeDash = { field: color.field, type: 'nominal', ...('sort' in color && { sort: color.sort }) }

  // points keep a one-point series visible
  if (mark === 'line')
    spec.mark = { point: true, ...(typeof spec.mark === 'string' ? { type: spec.mark } : spec.mark) }

  const errors: string[] = []
  const log = {
    level(this: unknown) { return this },
    error(...a: unknown[]) { errors.push(a.map(String).join(' ')); return this },
    warn() { return this },
    info() { return this },
    debug() { return this },
  }
  const net = loader()
  net.load = blocked
  net.sanitize = blocked
  const result = await embed(el, { ...(single && { width: 560, height: 260 }), ...spec } as any, {
    mode: 'vega-lite',
    actions: false,
    renderer: 'svg',
    ast: true,
    expr: expressionInterpreter,
    loader: net,
    logger: log as any,
    config: chartConfig(mode) as any,
  })
  if (errors.length) throw new Error(errors.join('; '))
  return () => result.finalize()
}
