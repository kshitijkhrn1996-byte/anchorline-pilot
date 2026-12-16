/**
 * Anchorline pilot — Gmail relay (Google Apps Script Web App).
 *
 * Lets the pilot running on GitHub Actions send and read mail as the account that
 * deploys this script, without SMTP/IMAP or app passwords.
 *
 * Setup: Project Settings -> Script properties -> add RELAY_SECRET = <long random string>.
 * Deploy -> New deployment -> Web app, Execute as: Me, Who has access: Anyone.
 *
 * GET  ?secret=...&action=fetch          -> new unread mail from the pilot owner (marked read)
 * GET  ?secret=...&action=ping           -> health check
 * POST {"secret","action":"send","to","subject","html"}
 * POST {"secret","action":"reply","id","html"}     (id = message id returned by fetch)
 */
var OWNER = 'squad_1@pg27.mesaschool.co';   // only mail from this address is returned
var ALLOWED_TO = [OWNER];                   // the relay can only send to these addresses

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function authorised_(secret) {
  var s = PropertiesService.getScriptProperties().getProperty('RELAY_SECRET');
  return s && s.length >= 16 && secret === s;
}

function doGet(e) {
  var p = (e && e.parameter) || {};
  if (!authorised_(p.secret)) return json_({ ok: false, error: 'unauthorised' });
  if (p.action === 'ping') return json_({ ok: true, account: Session.getEffectiveUser().getEmail() });
  if (p.action !== 'fetch') return json_({ ok: false, error: 'unknown action' });

  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var out = [];
    var threads = GmailApp.search('from:' + OWNER + ' is:unread newer_than:7d', 0, 50);
    threads.forEach(function (t) {
      t.getMessages().forEach(function (m) {
        if (!m.isUnread()) return;
        if (m.getFrom().toLowerCase().indexOf(OWNER) === -1) return;
        out.push({
          id: m.getId(),
          from: m.getFrom(),
          subject: m.getSubject(),
          date: m.getDate().toISOString(),
          body: m.getPlainBody().slice(0, 4000)
        });
        m.markRead();
      });
    });
    return json_({ ok: true, messages: out });
  } finally {
    lock.releaseLock();
  }
}

function doPost(e) {
  var b;
  try { b = JSON.parse(e.postData.contents); } catch (err) { return json_({ ok: false, error: 'bad json' }); }
  if (!authorised_(b.secret)) return json_({ ok: false, error: 'unauthorised' });

  if (b.action === 'send') {
    var to = String(b.to || OWNER).toLowerCase();
    if (ALLOWED_TO.indexOf(to) === -1) return json_({ ok: false, error: 'recipient not allowed' });
    GmailApp.sendEmail(to, String(b.subject || '(no subject)'), 'This report is HTML; open it in an HTML-capable mail client.',
                       { htmlBody: String(b.html || ''), name: 'Anchorline Pilot' });
    return json_({ ok: true });
  }
  if (b.action === 'reply') {
    var m = GmailApp.getMessageById(String(b.id));
    if (!m || m.getFrom().toLowerCase().indexOf(OWNER) === -1) return json_({ ok: false, error: 'message not found' });
    m.reply('Reply from Anchorline Pilot.', { htmlBody: String(b.html || ''), name: 'Anchorline Pilot' });
    return json_({ ok: true });
  }
  return json_({ ok: false, error: 'unknown action' });
}

/** Run once from the editor to grant Gmail permission and check the secret is set. */
function setupCheck() {
  var s = PropertiesService.getScriptProperties().getProperty('RELAY_SECRET');
  Logger.log('Secret set: ' + (s && s.length >= 16) + ' | unread from owner: ' +
             GmailApp.search('from:' + OWNER + ' is:unread newer_than:7d').length);
}

/* ------------------------------------------------------------------ scheduler
 * GitHub's own cron is unreliable for this repo, so this script starts the pilot runs.
 * Script property GITHUB_TOKEN = a GitHub token with access to the repo (Actions: write).
 * Run installScheduler() once from the editor; it adds a 10-minute time trigger for tick().
 */
var REPO = 'kshitijkhrn1996-byte/anchorline-pilot';
var WINDOWS = [  // UTC minutes since midnight, weekdays only
  { mode: 'open',  from: 13 * 60 + 40, to: 14 * 60 + 25 },   // 19:10-19:55 IST, before the US open
  { mode: 'close', from: 20 * 60 + 5,  to: 20 * 60 + 45 }    // 01:35-02:15 IST, before the US close
];

function dispatch_(mode) {
  var token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  var r = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/pilot.yml/dispatches', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    payload: JSON.stringify({ ref: 'main', inputs: { mode: mode } })
  });
  Logger.log(mode + ' -> HTTP ' + r.getResponseCode() + ' ' + r.getContentText());
  return r.getResponseCode() === 204;
}

function tick() {
  var now = new Date();
  var day = now.getUTCDay();
  var mins = now.getUTCHours() * 60 + now.getUTCMinutes();
  var date = now.toISOString().slice(0, 10);
  var props = PropertiesService.getScriptProperties();
  if (day >= 1 && day <= 5) {
    for (var i = 0; i < WINDOWS.length; i++) {
      var w = WINDOWS[i], key = 'last_' + w.mode;
      if (mins >= w.from && mins < w.to && props.getProperty(key) !== date) {
        if (dispatch_(w.mode)) props.setProperty(key, date);
        return;
      }
    }
  }
  // inbox check every 2 hours
  var last = Number(props.getProperty('last_inbox_ms') || 0);
  if (now.getTime() - last > 115 * 60 * 1000) {
    if (dispatch_('inbox')) props.setProperty('last_inbox_ms', String(now.getTime()));
  }
}

function installScheduler() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'tick') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('tick').timeBased().everyMinutes(10).create();
  Logger.log('Scheduler installed; token set: ' + !!PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN'));
}
