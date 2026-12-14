import axe from 'axe-core';

/** WCAG A/AA axe violations inside `node` (jsdom has no layout, so colour contrast is checked in e2e:a11y instead). */
export async function axeViolations(node: Element): Promise<string[]> {
  const r = await axe.run(node, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] },
    rules: { 'color-contrast': { enabled: false } },
  });
  return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
}
