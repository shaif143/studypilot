/**
 * Folder uploads: what is taken, what is left, and that nothing disappears
 * silently.
 */
import { describe, expect, it } from 'vitest';

import {
  mayNeedModel,
  partitionFiles,
  relativePathOf,
  titleFor,
} from '../../packages/app/src/lib/uploads';

function file(name: string, type = '', size = 10, path?: string): File {
  const made = new File([new Uint8Array(size)], name, { type });
  if (path) Object.defineProperty(made, 'webkitRelativePath', { value: path });
  return made;
}

describe('partitionFiles', () => {
  it('takes the supported files from a folder and reports the rest with a reason', () => {
    const { accepted, rejected } = partitionFiles([
      file('week-1.pdf', 'application/pdf', 10, 'Lectures/week-1.pdf'),
      file('week-2.pptx', '', 10, 'Lectures/week-2.pptx'),
      file('.DS_Store', '', 10, 'Lectures/.DS_Store'),
      file('notes.pages', '', 10, 'Lectures/notes.pages'),
      file('old.ppt', '', 10, 'Lectures/old.ppt'),
      file('empty.pdf', 'application/pdf', 0, 'Lectures/empty.pdf'),
      file('figure.png', 'image/png', 10, 'Lectures/figures/figure.png'),
    ]);
    expect(accepted.map(relativePathOf)).toEqual([
      'Lectures/figures/figure.png',
      'Lectures/old.ppt',
      'Lectures/week-1.pdf',
      'Lectures/week-2.pptx',
    ]);
    expect(rejected.map((r) => [r.file.name, r.reason])).toEqual([
      ['notes.pages', 'Not a supported type.'],
      ['empty.pdf', 'Empty file.'],
    ]);
  });

  it('drops a file chosen twice and keeps the same name in different folders', () => {
    const { accepted } = partitionFiles([
      file('a.pdf', 'application/pdf', 10, 'x/a.pdf'),
      file('a.pdf', 'application/pdf', 10, 'x/a.pdf'),
      file('a.pdf', 'application/pdf', 10, 'y/a.pdf'),
    ]);
    expect(accepted.map(relativePathOf)).toEqual(['x/a.pdf', 'y/a.pdf']);
  });

  it('judges a file with no declared type by its name', () => {
    const { accepted, rejected } = partitionFiles([file('deck.pptx'), file('deck.key')]);
    expect(accepted.map((f) => f.name)).toEqual(['deck.pptx']);
    expect(rejected.map((f) => f.file.name)).toEqual(['deck.key']);
  });

  it('takes notebooks and HTML pages, which tutorials arrive as', () => {
    const { accepted, rejected } = partitionFiles([
      file('Tutorial_2.ipynb'),
      file('Tutorial_2 - Copy.html', 'text/html'),
      file('saved.htm'),
      file('report.key'),
    ]);
    expect(accepted.map((f) => f.name)).toEqual([
      'saved.htm',
      'Tutorial_2 - Copy.html',
      'Tutorial_2.ipynb',
    ]);
    expect(rejected.map((f) => f.file.name)).toEqual(['report.key']);
    expect(mayNeedModel(file('Tutorial_2.ipynb'))).toBe(false);
  });

  it('takes what an assignment comes with: Word, code, data and text', () => {
    const { accepted, rejected } = partitionFiles([
      file('template.docx', '', 10, 'CW2/template.docx'),
      file('solver.py', '', 10, 'CW2/src/solver.py'),
      file('widths.csv', 'text/csv', 10, 'CW2/data/widths.csv'),
      file('README.md', '', 10, 'CW2/README.md'),
      file('model.bin', '', 10, 'CW2/model.bin'),
    ]);
    expect(accepted.map(relativePathOf)).toEqual([
      'CW2/data/widths.csv',
      'CW2/README.md',
      'CW2/src/solver.py',
      'CW2/template.docx',
    ]);
    expect(rejected.map((r) => r.file.name)).toEqual(['model.bin']);
  });

  it("leaves a project's tools behind without a word", () => {
    const { accepted, rejected } = partitionFiles([
      file('main.py', '', 10, 'CW2/main.py'),
      file('index.js', '', 10, 'CW2/node_modules/left-pad/index.js'),
      file('site.py', '', 10, 'CW2/venv/lib/site.py'),
      file('config', '', 10, 'CW2/.git/config'),
      file('cache.py', '', 10, 'CW2/src/__pycache__/cache.py'),
    ]);
    expect(accepted.map(relativePathOf)).toEqual(['CW2/main.py']);
    expect(rejected).toEqual([]);
  });
});

describe('titleFor', () => {
  it('strips one extension and nothing else', () => {
    expect(titleFor(file('Week 3 - Pooling.v2.pdf'))).toBe('Week 3 - Pooling.v2');
    expect(titleFor(file('README'))).toBe('README');
  });
});
