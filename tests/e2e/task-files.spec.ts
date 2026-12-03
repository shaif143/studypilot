/**
 * What comes with an assignment, and how the student writes.
 *
 * An assignment is a brief and a folder of other things. This walks the
 * part that needs no AI model: files and a whole folder are added beside a
 * brief, a folder can be filled before any of it is the brief, a project's
 * tools and what cannot be read are left out and said to be, and a sample of
 * the student's own writing is kept and can be taken away again.
 */
import { expect, test } from '@playwright/test';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

test.describe.configure({ mode: 'serial' });

let courseId = '';

test.beforeAll(async ({ browser }) => {
  const page = await browser.newPage();
  const course = await (
    await page.request.post('/api/courses', { data: { title: 'Files course', code: 'FIL1' } })
  ).json();
  courseId = course.id;
  await page.close();
});

function coursework(dir: string) {
  mkdirSync(resolve(dir, 'src'), { recursive: true });
  mkdirSync(resolve(dir, 'node_modules/left-pad'), { recursive: true });
  writeFileSync(resolve(dir, 'README.md'), '# Coursework 2\n\nRun solver.py first.\n');
  writeFileSync(resolve(dir, 'src/solver.py'), 'KERNEL = 3  # the size to justify\n');
  writeFileSync(resolve(dir, 'data.csv'), 'k,width\n3,7\n5,5\n');
  writeFileSync(resolve(dir, 'node_modules/left-pad/index.js'), 'module.exports = 1;\n');
  writeFileSync(resolve(dir, 'model.bin'), Buffer.from([0, 1, 2, 3]));
  writeFileSync(resolve(dir, '.DS_Store'), 'junk');
  return dir;
}

test('a brief is given the files that came with it, as files and as a folder', async ({ page }) => {
  await page.goto(`/courses/${courseId}/assignments`);
  await page.getByLabel('The assignment brief').setInputFiles({
    name: 'brief.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# Coursework 2\n\nTask 1. Justify the kernel size used in solver.py.\n'),
  });
  await page.getByRole('button', { name: 'Upload brief' }).click();

  const files = page.getByRole('list', { name: 'Files of this assignment' });
  await expect(page.getByText('No files yet.')).toBeVisible({ timeout: 30_000 });

  // --- one file ------------------------------------------------------------------
  await page.locator('input[aria-label="Files for this assignment"]').setInputFiles({
    name: 'marking.html',
    mimeType: 'text/html',
    buffer: Buffer.from(
      '<!doctype html><html><body><h1>Marking</h1><p>20 marks.</p></body></html>',
    ),
  });
  await expect(files.getByRole('listitem')).toHaveText([/marking\.html/], { timeout: 30_000 });
  // The brief had no folder; one was made for it, named after it.
  await expect(page.getByText(/Kept in the folder “brief”/)).toBeVisible();
  await expect(page.getByText('and 1 file that came with it')).toBeVisible();

  // --- a whole folder: its tools left behind, what cannot be read said to be ---------
  const folder = coursework(test.info().outputPath('cw2'));
  await page.locator('input[aria-label="Folder for this assignment"]').setInputFiles(folder);
  await expect(page.getByText('3 files added and read.')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/model\.bin: Not a supported type\./)).toBeVisible();
  await expect(files.getByRole('listitem')).toHaveCount(4);
  for (const name of ['README.md', 'solver.py', 'data.csv']) {
    await expect(files).toContainText(name);
  }
  await expect(files).not.toContainText('index.js');
  // What the models will be given is said before they are asked.
  await expect(
    page.getByText('Read in full: the brief and the 4 files of this assignment.'),
  ).toBeVisible();

  // --- one of them is taken away again ------------------------------------------------
  await page.getByRole('button', { name: 'Remove cw2/data.csv' }).click();
  await expect(files.getByRole('listitem')).toHaveCount(3);
});

test('a folder can be filled first, and one of its files chosen as the brief', async ({ page }) => {
  await page.goto(`/courses/${courseId}/assignments`);
  await page.getByRole('button', { name: 'New folder' }).click();
  await page.getByLabel('Folder name').fill('Coursework 3');
  await page.getByLabel('Folder name').press('Enter');
  const group = page.getByRole('list', { name: 'Files in Coursework 3' });

  await page.locator('input[aria-label="Files for Coursework 3"]').setInputFiles([
    {
      name: 'spec.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('Coursework 3\n\nTask 1. Explain padding in your own words.\n'),
    },
    { name: 'notes.py', mimeType: 'text/x-python', buffer: Buffer.from('PADDING = 1\n') },
  ]);
  await expect(page.getByText('Which of these is the brief?')).toBeVisible({ timeout: 30_000 });
  await expect(group.getByRole('listitem')).toHaveCount(2);

  await group.getByRole('button', { name: /spec\.txt/ }).click();
  // It is the brief now, open on the right, and the other file is one of its files.
  await expect(page.getByRole('heading', { name: 'spec', exact: true })).toBeVisible();
  await expect(
    page.getByRole('list', { name: 'Files of this assignment' }).getByRole('listitem'),
  ).toHaveText([/notes\.py/]);
});

test("a sample of the student's writing is kept, and can be removed", async ({ page }) => {
  await page.goto(`/courses/${courseId}/assignments`);
  const sample = page.locator('input[aria-label="A sample of your writing"]');

  await sample.setInputFiles({
    name: 'too-short.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('Not enough to go on.'),
  });
  await expect(page.getByText(/too little to show how you write/)).toBeVisible();

  const words = 'I measured it twice because the first reading looked wrong. '.repeat(30);
  await sample.setInputFiles({
    name: 'old-report.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from(words),
  });
  const kept = page.getByRole('list', { name: 'Your writing samples' });
  await expect(kept.getByRole('listitem')).toHaveText([/old-report\.txt\s*300 words/]);
  await expect(
    page.getByText('The finished work is written in your style, from your 1 writing sample.'),
  ).toBeVisible();

  await page.getByRole('button', { name: 'Remove old-report.txt' }).click();
  await expect(kept).toBeHidden();
  await expect(page.getByText(/Add a sample under “Your writing style”/)).toBeVisible();
});

test('deleting an assignment folder deletes what is in it, after asking', async ({ page }) => {
  const course = await (
    await page.request.post('/api/courses', { data: { title: 'Deleting course', code: 'DEL1' } })
  ).json();
  const [folder] = await (
    await page.request.post(`/api/courses/${course.id}/folders`, {
      data: { name: 'Coursework 9', section: 'assignments' },
    })
  ).json();
  const upload = (name: string, body: string, kind: string, folderId = folder.id) =>
    page.request.post(`/api/courses/${course.id}/documents`, {
      multipart: {
        file: { name, mimeType: 'text/plain', buffer: Buffer.from(body) },
        kind,
        folder_id: folderId,
      },
    });
  await upload('brief.md', '# Coursework 9\n\nTask 1. Explain padding.\n', 'assignment');
  await upload('notes.py', 'PADDING = 1\n', 'assignment_file');
  await upload('data.csv', 'k,width\n3,7\n', 'assignment_file');
  // Left by an earlier version: an assignment's file in no folder, on no screen.
  await upload('stray.py', 'STRAY = True\n', 'assignment_file', '');

  await page.goto(`/courses/${course.id}/assignments`);
  // What was left behind is said, and can be removed.
  await expect(
    page.getByText(/1 file is left in this course from an assignment folder/),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Delete it', exact: true }).click();
  await expect(page.getByText(/left in this course from an assignment folder/)).toBeHidden();

  // Deleting the folder is asked about, with what will go.
  await page.getByRole('button', { name: 'Delete the folder Coursework 9' }).click();
  await expect(
    page.getByText(/2 files of this assignment and 1 brief, with its guides and checked attempts/),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Delete folder', exact: true }).click();
  await expect(page.getByText('No assignment briefs yet')).toBeVisible();

  // Nothing of it is left in the course: not listed, not counted.
  const left = await (await page.request.get(`/api/documents?course_id=${course.id}`)).json();
  expect(left).toEqual([]);
  await page.goto('/courses');
  const card = page
    .locator('div')
    .filter({ hasText: /^Deleting course/ })
    .first();
  await expect(card).toBeVisible();
  const courses = await (await page.request.get('/api/courses')).json();
  expect(courses.find((item: { id: string }) => item.id === course.id).document_count).toBe(0);
});

test('a folder is linked without reading it, and has a place to say what is wanted', async ({
  page,
}) => {
  const course = await (
    await page.request.post('/api/courses', { data: { title: 'Folder chat course', code: 'FCH1' } })
  ).json();
  // A folder as a student has one: a brief, some code, and a data set nobody needs opened.
  const folder = test.info().outputPath('Coursework 7');
  mkdirSync(resolve(folder, 'recordings'), { recursive: true });
  writeFileSync(resolve(folder, 'brief.md'), '# Coursework 7\n\nTask 1. Explain padding.\n');
  writeFileSync(resolve(folder, 'solver.py'), 'KERNEL = 3\n');
  for (let index = 0; index < 150; index += 1) {
    writeFileSync(resolve(folder, 'recordings', `clip${index}.wav`), 'RIFF');
  }

  const started = Date.now();
  const linked = await page.request.post('/api/workspaces', {
    data: { course_id: course.id, path: folder },
  });
  expect(linked.status()).toBe(201);
  // At once: a link is a path. Nothing in the folder became a document of the course.
  expect(Date.now() - started).toBeLessThan(3000);
  expect((await linked.json()).file_count).toBe(152);
  expect(await (await page.request.get(`/api/documents?course_id=${course.id}`)).json()).toEqual(
    [],
  );

  await page.goto(`/courses/${course.id}/assignments`);
  const list = page.getByRole('list', { name: 'Linked folders' });
  await expect(list.getByRole('listitem')).toHaveText([/Coursework 7\s*152 files/]);
  await list.getByRole('button', { name: /Coursework 7/ }).click();

  // The folder, what is in it, and the box to say what is wanted.
  await expect(page.getByRole('heading', { name: 'Coursework 7', exact: true })).toBeVisible();
  await expect(page.getByText(/152 files, .*150 \.wav/).first()).toBeVisible();
  await expect(page.getByText(/nothing was copied or indexed/)).toBeVisible();
  // It opens on every model working together: who can take part, and a box for the request.
  await expect(page.getByRole('tab', { name: 'All models' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.getByRole('heading', { name: 'Do it with all your models' })).toBeVisible();
  await expect(page.getByLabel('What you want done in this folder')).toBeVisible();
  // No cloud model in this run, so it cannot start, and says how many it needs.
  await expect(page.getByText(/This needs at least two models/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toBeDisabled();

  // The other way of working in it: one conversation with Claude.
  await page.getByRole('tab', { name: 'Chat with Claude' }).click();
  await expect(
    page.getByRole('heading', { name: 'What should be done in “Coursework 7”?' }),
  ).toBeVisible();
  // No Claude key in this run, so it says what is missing instead of offering a dead box.
  await expect(page.getByText('Claude is not set up yet')).toBeVisible();

  await page.getByRole('button', { name: 'Unlink' }).click();
  await expect(list).toBeHidden();
  // Only the link went.
  expect(await (await page.request.get('/api/workspaces')).json()).toMatchObject({
    workspaces: [],
  });
});

test('a very large selection is held until it is asked for', async ({ page }) => {
  const course = await (
    await page.request.post('/api/courses', { data: { title: 'Big folder course', code: 'BIG1' } })
  ).json();
  await page.request.post(`/api/courses/${course.id}/documents`, {
    multipart: {
      file: {
        name: 'brief.md',
        mimeType: 'text/markdown',
        buffer: Buffer.from('# Brief\n\nDo it.\n'),
      },
      kind: 'assignment',
    },
  });
  const folder = test.info().outputPath('dataset');
  mkdirSync(folder, { recursive: true });
  for (let index = 0; index < 90; index += 1) {
    writeFileSync(resolve(folder, `row${index}.txt`), `row ${index}\n`);
  }
  await page.goto(`/courses/${course.id}/assignments`);
  await page.locator('input[aria-label="Folder for this assignment"]').setInputFiles(folder);
  // Ninety files are not read one by one without being asked for.
  await expect(
    page.getByText(/That is 90 files\. Adding them reads and indexes every one/),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(page.getByText(/That is 90 files/)).toBeHidden();
  await expect(page.getByText('No files yet.')).toBeVisible();
  expect(
    (await (await page.request.get(`/api/documents?course_id=${course.id}`)).json()).length,
  ).toBe(1);
});
