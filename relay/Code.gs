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
