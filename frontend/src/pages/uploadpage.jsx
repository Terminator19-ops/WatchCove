import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';

export default function UploadPage() {
  const [file, setFile] = useState(null);
  const [quota, setQuota] = useState(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    api('/videos/quota').then(value => { if (active) setQuota(value); }).catch(error => { if (active) setMessage(error.message); });
    return () => { active = false; };
  }, []);
  async function upload(event) {
    event.preventDefault();
    if (!file) return;
    setBusy(true); setMessage('Checking available storage…');
    try {
      const check = await api(`/videos/quota/preflight?size_bytes=${file.size}`);
      setQuota(check);
      if (!check.fits) throw new Error(check.reason || 'Storage quota exceeded');
      const body = new FormData(); body.append('file', file);
      setMessage('Uploading and validating your video…');
      const result = await api('/upload', { method: 'POST', body });
      setMessage(`Uploaded ${result.original_filename}. Open your library to play it.`);
      setQuota(await api('/videos/quota'));
    } catch (error) { setMessage(error.message); }
    finally { setBusy(false); }
  }
  return <main>
    <h1>Upload video</h1>
    {quota && <p>Storage: {quota.used_bytes.toLocaleString()} of {quota.quota_bytes.toLocaleString()} bytes used. {quota.remaining_bytes.toLocaleString()} bytes remaining.</p>}
    <p>MP4, MOV or WebM; maximum 500 MiB. Your video stays private.</p>
    <form onSubmit={upload}>
      <label>Video file <input type="file" accept=".mp4,.mov,.webm" disabled={busy} onChange={event => { setFile(event.target.files[0] || null); setMessage(''); }} required /></label>
      {file && <p>{file.name} — {file.size.toLocaleString()} bytes</p>}
      <button disabled={busy || !file}>{busy ? 'Uploading…' : 'Upload'}</button>
    </form>
    {message && <p role="status">{message}</p>}
    <Link to="/library">Open library</Link>
  </main>;
}
