/** @OnlyCurrentDoc  (Google then asks for access to THIS sheet only, not to all of your spreadsheets.) */

/**
 * The Leads Miner and Qualifier's helper inside YOUR Google Sheet.
 *
 * What it does: the miner on your PC sends it new leads, and it appends them to the "Leads" tab. It can also read
 * back which businesses are already in the sheet (so the miner never pays twice for one), and send you the daily
 * summary email from your own Gmail.
 *
 * Why it exists: writing to Google Sheets from a program normally needs a Google Cloud login that expires every 7
 * days for personal projects. A script inside your own sheet needs none of that.
 *
 * Safety:
 *  - Every request must carry TOKEN. Without it the script answers "wrong token" and does nothing.
 *  - It only ever ADDS rows below the last one. It never edits or deletes a row.
 *  - It refuses to write when the sheet's header row is not exactly the miner's column list, so a moved column can
 *    never shift your data.
 *  - Every append carries a batch id, and the last 30 ids are remembered: when a connection drops after the rows
 *    were written and the miner sends the same batch again, the rows are not written twice.
 *  - Email: one address per message and at most MAX_EMAILS_A_DAY a day. The miner sends one a day; the limit
 *    means that even someone who got hold of the token could not use your Gmail to send mail in bulk.
 *
 * Setup: onboarding/google-sheet.md, step by step. `python -m miner sheet-setup` writes a copy of this file with your
 * token already filled in (apps-script/Code.local.gs). Paste THAT copy, not this one.
 */
var TOKEN = 'PASTE-TOKEN-HERE';
var TAB = 'Leads';
var VERSION = '2';
// The same list, in the same order, as miner/leadnorm.py COLUMNS. The miner's self-test checks they match.
var COLUMNS = [
  'Business Name', 'Category', 'Phone', 'Phone (international)', 'Email', 'Website', 'Street', 'City', 'Region',
  'Postal Code', 'Country', 'Rating', 'Reviews', 'Hours Closed / Week', 'Review Signal', 'Review Quote',
  'Google Ads', 'Facebook Ads', 'Facebook Page', 'Hiring', 'Website Signals', 'Signals Found', 'Flags',
  'Google Maps Link', 'Email Source', 'Found On', 'Place ID'
];
var NUMBER_COLUMNS = ['Rating', 'Reviews', 'Hours Closed / Week', 'Review Signal', 'Signals Found'];
var MAX_EMAILS_A_DAY = 5;
// Google's limit for one spreadsheet, all tabs together. At 27 columns that is about 370,000 leads.
var CELL_LIMIT = 10000000;
var MAX_READBACK_ROWS = 2000;
var MAX_KEYS_PAGE = 50000;

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function sheet_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sh = ss.getSheetByName(TAB);
  if (!sh) {
    sh = ss.insertSheet(TAB);
  }
  if (sh.getLastRow() === 0) {
    sh.getRange(1, 1, 1, COLUMNS.length).setValues([COLUMNS]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  return sh;
}

// Cells in the whole spreadsheet, empty ones included: Google counts the grid, not what is written in it.
function cells_() {
  var n = 0;
  var tabs = SpreadsheetApp.getActiveSpreadsheet().getSheets();
  for (var i = 0; i < tabs.length; i++) {
    n += tabs[i].getMaxRows() * tabs[i].getMaxColumns();
  }
  return n;
}

// How many more leads fit: the empty rows already in the tab, plus the rows the cell limit still allows.
function rowsLeft_(sh) {
  var cols = Math.max(sh.getMaxColumns(), COLUMNS.length);
  return Math.max(0, sh.getMaxRows() - sh.getLastRow()) + Math.max(0, Math.floor((CELL_LIMIT - cells_()) / cols));
}

function headerOk_(sh) {
  var head = sh.getRange(1, 1, 1, COLUMNS.length).getValues()[0];
  for (var i = 0; i < COLUMNS.length; i++) {
    if (String(head[i]).trim() !== COLUMNS[i]) {
      return false;
    }
  }
  return true;
}

function doPost(e) {
  var req;
  try {
    req = JSON.parse(e.postData.contents);
  } catch (err) {
    return reply_({ok: false, error: 'the request was not JSON'});
  }
  if (!req || req.token !== TOKEN || TOKEN === 'PASTE-TOKEN-HERE') {
    return reply_({ok: false, error: 'wrong token'});
  }
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    return reply_({ok: false, error: 'the sheet is busy (another write is running); try again in a minute'});
  }
  try {
    var sh = sheet_();
    if (req.action === 'ping') {
      return reply_({ok: true, version: VERSION, header_ok: headerOk_(sh), rows: Math.max(0, sh.getLastRow() - 1),
                     rows_left: rowsLeft_(sh)});
    }
    if (!headerOk_(sh)) {
      return reply_({ok: false, error: 'the header row of the "' + TAB + '" tab is not the miner\'s column list. ' +
                     'Nothing was written. Restore row 1 from the template.'});
    }
    if (req.action === 'keys') {
      // Page by page, and only the four columns that identify a business: a full sheet holds about 370,000 rows,
      // and reading every column of all of them in one answer would pass Apps Script's time and size limits.
      var total = Math.max(0, sh.getLastRow() - 1);
      var offset = Math.max(0, Math.floor(Number(req.offset) || 0));
      var limit = Math.min(MAX_KEYS_PAGE, Math.max(1, Math.floor(Number(req.limit) || MAX_KEYS_PAGE)));
      var n = Math.min(limit, total - offset);
      var keys = [];
      if (n > 0) {
        var col = function (name) {
          return sh.getRange(2 + offset, COLUMNS.indexOf(name) + 1, n, 1).getValues();
        };
        var ids = col('Place ID'), tels = col('Phone (international)'), names = col('Business Name');
        var streets = col('Street');
        for (var r = 0; r < n; r++) {
          keys.push([String(ids[r][0]), String(tels[r][0]), String(names[r][0]), String(streets[r][0])]);
        }
      }
      return reply_({ok: true, keys: keys, total: total, offset: offset});
    }
    if (req.action === 'append') {
      if (JSON.stringify(req.columns) !== JSON.stringify(COLUMNS)) {
        return reply_({ok: false, error: 'the miner and this script have different column lists: update the script'});
      }
      var rows = req.rows || [];
      if (!rows.length) {
        return reply_({ok: true, appended: 0});
      }
      var props = PropertiesService.getScriptProperties();
      var done = JSON.parse(props.getProperty('batches') || '{}');
      if (req.batch && done[req.batch]) {
        return reply_(done[req.batch]);            // this batch was already written: answer as before, write nothing
      }
      var first = sh.getLastRow() + 1;
      var need = first + rows.length - 1 - sh.getMaxRows();
      if (need > 0) {
        // A tab has a fixed number of rows (1,000 in a new sheet), and Google refuses to write below the last one.
        if (need * Math.max(sh.getMaxColumns(), COLUMNS.length) + cells_() > CELL_LIMIT) {
          return reply_({ok: false, error: 'the spreadsheet is full (Google allows 10 million cells in one ' +
                                           'spreadsheet). Nothing was written. Make a new sheet for new leads.'});
        }
        sh.insertRowsAfter(sh.getMaxRows(), need);
      }
      var range = sh.getRange(first, 1, rows.length, COLUMNS.length);
      // Text columns are set to plain text BEFORE writing: otherwise "+441614960000" becomes a number and loses
      // its "+", and a cell starting with "=" would run as a formula.
      for (var c = 0; c < COLUMNS.length; c++) {
        if (NUMBER_COLUMNS.indexOf(COLUMNS[c]) < 0) {
          sh.getRange(first, c + 1, rows.length, 1).setNumberFormat('@');
        }
      }
      range.setValues(rows);
      var result = {ok: true, appended: rows.length, first_row: first, last_row: first + rows.length - 1};
      if (req.batch) {
        done[req.batch] = result;
        var ids = Object.keys(done);
        while (ids.length > 30) {
          delete done[ids.shift()];
        }
        props.setProperty('batches', JSON.stringify(done));
      }
      return reply_(result);
    }
    if (req.action === 'readback') {
      var first = Number(req.first_row), last = Number(req.last_row);
      var count = last - first + 1;
      if (Math.floor(first) !== first || Math.floor(last) !== last || first < 2 || count < 1 ||
          count > MAX_READBACK_ROWS) {
        return reply_({ok: false, error: 'first_row and last_row must be whole row numbers from 2, at most ' +
                                        MAX_READBACK_ROWS + ' rows'});
      }
      return reply_({ok: true, rows: sh.getRange(first, 1, count, COLUMNS.length).getDisplayValues()});
    }
    if (req.action === 'email') {
      var to = String(req.to || Session.getEffectiveUser().getEmail()).trim();
      if (!/^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/.test(to)) {
        return reply_({ok: false, error: 'email: one address only'});
      }
      var props2 = PropertiesService.getScriptProperties();
      var dayKey = 'emails_' + new Date().toISOString().slice(0, 10);
      var sentToday = Number(props2.getProperty(dayKey) || 0);
      if (sentToday >= MAX_EMAILS_A_DAY) {
        return reply_({ok: false, error: 'email: the limit of ' + MAX_EMAILS_A_DAY + ' a day is reached'});
      }
      props2.setProperty(dayKey, String(sentToday + 1));
      var body = String(req.body || '') + '\n\nYour sheet: ' + SpreadsheetApp.getActiveSpreadsheet().getUrl();
      MailApp.sendEmail(to, String(req.subject || 'Leads Miner and Qualifier'), body);
      return reply_({ok: true, sent: true});
    }
    return reply_({ok: false, error: 'unknown action'});
  } catch (err) {
    return reply_({ok: false, error: String(err)});
  } finally {
    lock.releaseLock();
  }
}

/** Run this once from the editor (select "authorize" and press Run) so Google asks for your permission. */
function authorize() {
  sheet_();
  Logger.log('Ready. Mail quota left today: ' + MailApp.getRemainingDailyQuota());
}
