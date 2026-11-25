export const c = {
  surface: '#151515', raised: '#1F1F1F', red: '#D73535', redText: '#EF6A6A', text: '#F5F5F5',
  text2: '#B5B5B5', faint: '#777777', border: '#333333', tint: '#2A1A1A',
}

export const mermaidTheme = {
  darkMode: true, fontFamily: 'Ubuntu, sans-serif', background: c.raised,
  primaryColor: c.tint, primaryTextColor: c.text, primaryBorderColor: c.red,
  secondaryColor: c.surface, tertiaryColor: c.surface, lineColor: c.text2, textColor: c.text,
  edgeLabelBackground: c.raised, actorBkg: c.tint, actorBorder: c.red, actorTextColor: c.text,
  signalColor: c.text2, signalTextColor: c.text, noteBkgColor: c.surface, noteBorderColor: c.border,
  noteTextColor: c.text2,
}

export const chartConfig = {
  background: c.raised, font: 'Ubuntu', view: { stroke: null },
  title: { color: c.text, fontSize: 15 },
  range: { category: [c.red, c.text, c.faint, c.redText, c.text2] },
  mark: { color: c.red },
  text: { color: c.text, fontSize: 13 },
  axis: {
    labelColor: c.text2, titleColor: c.text2, gridColor: c.border, domainColor: c.border,
    tickColor: c.border, labelFontSize: 13, titleFontSize: 13,
  },
  axisX: { labelAngle: 0, labelOverlap: true },
  legend: { labelColor: c.text2, titleColor: c.text2, labelFontSize: 13, titleFontSize: 13, symbolSize: 150 },
  header: { labelColor: c.text2, titleColor: c.text2, labelFontSize: 13 },
}
