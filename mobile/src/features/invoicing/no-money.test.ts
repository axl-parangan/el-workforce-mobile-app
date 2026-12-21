/** Invoices show hours only (ADR 015): no currency symbol and no money field in the feature. */

// eslint-disable-next-line @typescript-eslint/no-require-imports
const fs = require('node:fs') as {
  readdirSync: (path: string, options: { recursive: true }) => string[];
  readFileSync: (path: string, encoding: 'utf8') => string;
};

const ROOT = `${process.cwd()}/src/features/invoicing`;

function sources(): { file: string; code: string }[] {
  return fs
    .readdirSync(ROOT, { recursive: true })
    .map((file) => file.replace(/\\/g, '/'))
    .filter((file) => /\.tsx?$/.test(file) && !/\.test\.tsx?$/.test(file))
    .map((file) => ({
      file,
      code: fs
        .readFileSync(`${ROOT}/${file}`, 'utf8')
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/^\s*\/\/.*$/gm, ''),
    }));
}

it('scans real source files', () => {
  expect(sources().map((s) => s.file)).toEqual(
    expect.arrayContaining(['schemas.ts', 'api.ts', 'screens/invoice-screen.tsx']),
  );
});

it('contains no currency symbol or code', () => {
  for (const { file, code } of sources()) {
    expect({ file, found: /[€£¥]|\bCAD\b|\bUSD\b|\$(?!\{)/.exec(code)?.[0] }).toEqual({
      file,
      found: undefined,
    });
  }
});

it('contains no money field or label', () => {
  for (const { file, code } of sources()) {
    const found =
      /\b(amount|gross|price|tax|money|balance|currency|hourly_rate|unit_rate|final_amount)\b/i.exec(
        code,
      )?.[0];
    expect({ file, found }).toEqual({ file, found: undefined });
  }
});
