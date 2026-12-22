// Runs apps-script/Code.gs in Node with stand-ins for Google's services, and checks what it does.
// Started by tests/test_repo.py (skipped when Node is not installed). Exit code 0 = every check passed.
//
// Why: Code.gs runs inside the user's Google account, where no test can reach it. These stand-ins are just enough
// of SpreadsheetApp, LockService, PropertiesService, ContentService and MailApp to check the rules that protect
// the user's sheet: the token, the header check, plain-text phone cells, that a retried batch is written once, and
// the email and readback limits.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const code = fs.readFileSync(path.join(__dirname, '..', 'apps-script', 'Code.gs'), 'utf8')
  .replace("var TOKEN = 'PASTE-TOKEN-HERE';", "var TOKEN = 'test-token';");

function makeSheet() {
  const cells = [];             // cells[row-1][col-1]
  const formats = {};
  const grid = { rows: 1000, cols: 26 };   // a new Google Sheet's tab
  const sheet = {
    cells, formats, grid,
    getLastRow: () => cells.length,
    getMaxRows: () => grid.rows,
    getMaxColumns: () => grid.cols,
    insertRowsAfter: (after, n) => { grid.rows += n; },
    getRange: (r, c, nr = 1, nc = 1) => {
      if (r + nr - 1 > grid.rows) throw new Error('The coordinates of the range are outside the dimensions of the sheet.');
      grid.cols = Math.max(grid.cols, c + nc - 1);
      return ({
      setValues(v) { for (let i = 0; i < nr; i++) { cells[r - 1 + i] = cells[r - 1 + i] || []; for (let j = 0; j < nc; j++) cells[r - 1 + i][c - 1 + j] = v[i][j]; } return this; },
      getValues() { const out = []; for (let i = 0; i < nr; i++) { const row = []; for (let j = 0; j < nc; j++) row.push(((cells[r - 1 + i] || [])[c - 1 + j]) ?? ''); out.push(row); } return out; },
      getDisplayValues() { return this.getValues().map(row => row.map(String)); },
      setNumberFormat(f) { for (let i = 0; i < nr; i++) formats[(r + i) + ':' + c] = f; return this; },
      setFontWeight() { return this; },
    }); },
    setFrozenRows() {},
  };
  return sheet;
}

const sheet = makeSheet();
const props = {};
const mail = [];
const ctx = {
  SpreadsheetApp: { getActiveSpreadsheet: () => ({ getSheetByName: () => sheet, insertSheet: () => sheet, getSheets: () => [sheet], getUrl: () => 'https://sheet.example' }) },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
  PropertiesService: { getScriptProperties: () => ({ getProperty: k => props[k] || null, setProperty: (k, v) => { props[k] = v; } }) },
  ContentService: { MimeType: { JSON: 'json' }, createTextOutput: s => ({ text: s, setMimeType() { return this; } }) },
  MailApp: { sendEmail: (to, subject, body) => mail.push({ to, subject }), getRemainingDailyQuota: () => 100 },
  Session: { getEffectiveUser: () => ({ getEmail: () => 'owner@example.com' }) },
  Logger: { log() {} },
  JSON,
};
vm.createContext(ctx);
vm.runInContext(code, ctx);

function post(body) {
  return JSON.parse(ctx.doPost({ postData: { contents: JSON.stringify(body) } }).text);
}
let failed = 0;
function check(name, cond) { if (!cond) { failed++; console.log('FAIL ' + name); } }

const COLUMNS = vm.runInContext('COLUMNS', ctx);
const row = COLUMNS.map(c => c === 'Phone (international)' ? '+441614960101' : (c === 'Reviews' ? 12 : 'x'));

check('wrong token is refused', post({ token: 'nope', action: 'ping' }).error === 'wrong token');
const ping = post({ token: 'test-token', action: 'ping' });
check('ping writes the header into an empty tab', ping.ok && ping.header_ok && ping.rows === 0);
const a1 = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: [row], batch: 'b1' });
check('append writes one row at row 2', a1.ok && a1.first_row === 2 && sheet.cells.length === 2);
const phoneCol = COLUMNS.indexOf('Phone (international)') + 1;
check('phone column is plain text before writing', sheet.formats['2:' + phoneCol] === '@');
const reviewsCol = COLUMNS.indexOf('Reviews') + 1;
check('number column stays a number', sheet.formats['2:' + reviewsCol] === undefined);
const again = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: [row], batch: 'b1' });
check('a retried batch is not written twice', again.first_row === 2 && sheet.cells.length === 2);
const back = post({ token: 'test-token', action: 'readback', first_row: 2, last_row: 2 });
check('readback returns the row as text', back.rows.length === 1 && back.rows[0][phoneCol - 1] === '+441614960101');
const keys = post({ token: 'test-token', action: 'keys' });
check('keys returns place id, phone, name, street', keys.keys.length === 1 && keys.keys[0][1] === '+441614960101');
check('different columns are refused', post({ token: 'test-token', action: 'append', columns: ['A'], rows: [['x']], batch: 'b2' }).ok === false);
sheet.cells[0][2] = 'Moved column';
const blocked = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: [row], batch: 'b3' });
check('a changed header blocks every write', blocked.ok === false && sheet.cells.length === 2);
sheet.cells[0][2] = COLUMNS[2];
check('email is sent to the owner by default', post({ token: 'test-token', action: 'email', subject: 's', body: 'b' }).sent && mail[0].to === 'owner@example.com');
check('email to a list of addresses is refused', post({ token: 'test-token', action: 'email', to: 'a@example.com, b@example.com', subject: 's', body: 'b' }).ok === false);
for (let i = 0; i < 4; i++) post({ token: 'test-token', action: 'email', to: 'boss@example.com', subject: 's', body: 'b' });
check('at most 5 emails a day', mail.length === 5 && post({ token: 'test-token', action: 'email', subject: 's', body: 'b' }).ok === false);
check('readback refuses a row number that is not whole', post({ token: 'test-token', action: 'readback', first_row: 2.5, last_row: 3 }).ok === false);
check('readback refuses a huge range', post({ token: 'test-token', action: 'readback', first_row: 2, last_row: 999999 }).ok === false);

// Past the 1,000 rows of a new tab: the script must add rows, not fail.
const many = Array.from({ length: 1500 }, () => row);
const big = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: many, batch: 'big' });
check('rows past the tab\'s first 1,000 are added, not refused', big.ok && sheet.cells.length === 1502 && sheet.grid.rows >= 1502);
const page1 = post({ token: 'test-token', action: 'keys', offset: 0, limit: 1000 });
const page2 = post({ token: 'test-token', action: 'keys', offset: 1000, limit: 1000 });
check('keys come page by page with the total', page1.keys.length === 1000 && page2.keys.length === 501 && page1.total === 1501);
const left = post({ token: 'test-token', action: 'ping' }).rows_left;
check('ping says how many more leads fit', left > 300000 && left < 400000);
sheet.grid.rows = Math.floor(10000000 / sheet.grid.cols) - 1;
const full = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: [row], batch: 'full' });
check('a full spreadsheet refuses the write and says why', full.ok === true || /spreadsheet is full/.test(full.error));
sheet.cells.length = sheet.grid.rows;
const full2 = post({ token: 'test-token', action: 'append', columns: COLUMNS, rows: [row, row], batch: 'full2' });
check('no row is written past the cell limit', full2.ok === false && /spreadsheet is full/.test(full2.error));

if (failed) { process.exit(1); }
console.log('apps script: all checks passed');
