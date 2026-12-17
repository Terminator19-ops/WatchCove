import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';

export default function LibraryPage() {
  const [videos, setVideos] = useState([]);
  const [quota, setQuota] = useState(null);
  const [viewing, setViewing] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(null);
  const [title, setTitle] = useState('');
  const load = useCallback(async () => {
    try {
      const [rows, usage, allowance] = await Promise.all([api('/videos'), api('/videos/quota'), api('/playback/usage')]);
      setVideos(rows); setQuota(usage); setViewing(allowance);
    } catch (failure) { setError(failure.message); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => { if (active) return load(); });
    return () => { active = false; };
  }, [load]);
  async function rename(event, id) {
    event.preventDefault(); setBusy(true); setError('');
    try { await api(`/videos/${id}`, { method: 'PATCH', body: { title } }); setEditing(null); await load(); }
    catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  }
  async function remove(video) {
    if (!window.confirm(`Permanently delete “${video.title}”? This cannot be undone.`)) return;
    setBusy(true); setError('');
    try { await api(`/videos/${video.video_id}`, { method: 'DELETE' }); await load(); }
    catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  }
  return <main>
    <h1>Your library</h1>
    <p><Link to="/upload">Upload a video</Link> <button onClick={() => { setLoading(true); setError(''); load(); }} disabled={loading || busy}>Refresh</button></p>
    {quota && <p>Storage: {quota.used_bytes.toLocaleString()} / {quota.quota_bytes.toLocaleString()} bytes. {quota.remaining_bytes.toLocaleString()} bytes remaining.</p>}
    {viewing && <p>Viewing time available: {Math.floor(viewing.remaining_seconds / 60)} minutes {Math.floor(viewing.remaining_seconds % 60)} seconds in your rolling seven-day allowance.</p>}
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">Loading library…</p>}
    {!loading && !error && videos.length === 0 && <p>Your library is empty.</p>}
    <ul>{videos.map(video => <li key={video.video_id}>
      <h2>{video.title || video.original_filename}</h2>
      <p>Original filename: {video.original_filename}. Size: {video.file_size.toLocaleString()} bytes.</p>
      <p>Uploaded: {new Date(video.uploaded_at).toLocaleString()}</p>
      <Link to={`/player/${video.video_id}`}>Play</Link>{' '}
      <button disabled={busy} onClick={() => { setEditing(video.video_id); setTitle(video.title || video.original_filename); }}>Rename</button>{' '}
      <button disabled={busy} onClick={() => remove(video)}>Delete</button>
      {editing === video.video_id && <form onSubmit={event => rename(event, video.video_id)}>
        <label>New title <input value={title} onChange={event => setTitle(event.target.value)} required maxLength={255} /></label>
        <button disabled={busy || !title.trim()}>Save title</button>
        <button type="button" onClick={() => setEditing(null)}>Cancel</button>
      </form>}
    </li>)}</ul>
  </main>;
}
