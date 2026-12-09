/**
 * Pemicu KKN tracker (Google Apps Script).
 *
 * Jadwal GitHub Actions sering telat berjam-jam, jadi skrip ini yang "membangunkan" GitHub:
 *  - tiap 15 menit  → jalankan workflow proses.yml (baca & catat pesan Discord)
 *  - tiap ±23.00 WIB → jalankan proses.yml lalu rekap.yml untuk tanggal hari itu
 * Cron di GitHub tetap ada sebagai cadangan; rekap tidak akan terkirim dua kali untuk tanggal yang sama.
 *
 * Token GitHub disimpan di Project Settings → Script Properties dengan nama GITHUB_TOKEN
 * (fine-grained token khusus repo kkn-tracker, izin Actions: Read and write). Jangan tulis token di kode ini.
 *
 * Cara pakai: tempel seluruh file ini, simpan, lalu jalankan fungsi pasangPemicu() sekali.
 */

const REPO = 'peterikkkkk/kkn-tracker';
const BRANCH = 'main';
const ZONA = 'Asia/Jakarta';

function dispatch_(workflow, inputs) {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('GITHUB_TOKEN belum diisi di Script Properties');
  const res = UrlFetchApp.fetch(
    'https://api.github.com/repos/' + REPO + '/actions/workflows/' + workflow + '/dispatches',
    {
      method: 'post',
      contentType: 'application/json',
      headers: {
        Authorization: 'Bearer ' + token,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
      },
      payload: JSON.stringify({ ref: BRANCH, inputs: inputs || {} }),
      muteHttpExceptions: true,
    }
  );
  const code = res.getResponseCode();
  if (code !== 204 && code !== 200) {
    throw new Error(workflow + ' gagal dipicu: HTTP ' + code + ' ' + res.getContentText().slice(0, 300));
  }
  console.log(workflow + ' dipicu ' + JSON.stringify(inputs || {}));
}

/** Dipanggil pemicu tiap 15 menit. */
function prosesTiap15Menit() {
  dispatch_('proses.yml', {});
}

/** Dipanggil pemicu harian sekitar 23.00 WIB. */
function rekapHarian() {
  const now = new Date();
  const jam = Number(Utilities.formatDate(now, ZONA, 'H'));
  // Kalau pemicu baru jalan lewat tengah malam, yang direkap tetap tanggal kemarin.
  const hari = jam < 12 ? new Date(now.getTime() - 24 * 3600 * 1000) : now;
  const tanggal = Utilities.formatDate(hari, ZONA, 'yyyy-MM-dd');
  dispatch_('proses.yml', {});      // catat pesan terakhir dulu
  Utilities.sleep(150 * 1000);      // beri waktu ±2,5 menit sebelum rekap
  dispatch_('rekap.yml', { tanggal: tanggal });
}

/** Jalankan SEKALI untuk memasang kedua pemicu (aman diulang: pemicu lama dihapus dulu). */
function pasangPemicu() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (['prosesTiap15Menit', 'rekapHarian'].indexOf(t.getHandlerFunction()) >= 0) ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('prosesTiap15Menit').timeBased().everyMinutes(15).create();
  ScriptApp.newTrigger('rekapHarian').timeBased().everyDays(1).atHour(23).nearMinute(0).inTimezone(ZONA).create();
  console.log('Pemicu terpasang: proses tiap 15 menit, rekap harian ±23.00 WIB');
}

/** Cek token tanpa menjalankan apa pun. */
function cekToken() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('GITHUB_TOKEN belum diisi di Script Properties');
  const res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows', {
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    muteHttpExceptions: true,
  });
  console.log('HTTP ' + res.getResponseCode() + (res.getResponseCode() === 200 ? ' — token OK' : ' — ' + res.getContentText().slice(0, 300)));
}
