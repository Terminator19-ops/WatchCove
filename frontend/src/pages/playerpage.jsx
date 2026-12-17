import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api.js';
import { createPlaybackClient } from '../playback-client.js';

export default function PlayerPage() {
  const { videoId } = useParams();
  const video = useRef(null);
  const client = useRef(null);
  const playing = useRef(false);
  const generation = useRef(0);
  const [lease, setLease] = useState(null);
  const [remaining, setRemaining] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  function halt(message) {
    playing.current = false;
    video.current?.pause();
    video.current?.removeAttribute('src');
    video.current?.load();
    setLease(null);
    setError(message);
    const previous = client.current;
    client.current = null;
    previous?.stop().catch(() => {});
  }

  function report(value) {
    playing.current = value;
    const current = client.current;
    if (!current) return;
    current.report(value).then(result => {
      if (current !== client.current || !result) return;
      setRemaining(result.remaining_seconds);
      if (result.remaining_seconds <= 0) halt('Your viewing allowance is used up. Time becomes available as earlier viewing leaves the seven-day window.');
    }).catch(failure => {
      if (current === client.current) halt(`${failure.message} Start playback again when your connection and allowance are available.`);
    });
  }

  useEffect(() => {
    const interval = setInterval(() => report(playing.current), 5000);
    return () => {
      clearInterval(interval);
      generation.current += 1;
      const previous = client.current;
      client.current = null;
      previous?.stop().catch(() => {});
    };
    // The reporting function reads current state from refs rather than capturing a lease.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videoId]);

  async function start() {
    setBusy(true); setError('');
    const attempt = ++generation.current;
    try {
      const result = await api('/playback', { method: 'POST', body: { video_id: videoId } });
      const next = createPlaybackClient(api, result.id);
      if (attempt !== generation.current) { await next.stop(); return; }
      client.current = next;
      playing.current = false;
      setRemaining(result.remaining_seconds);
      setLease(result.id);
    } catch (failure) { if (attempt === generation.current) setError(failure.message); }
    finally { if (attempt === generation.current) setBusy(false); }
  }

  if (!videoId) return <main><h1>Player</h1><Link to="/library">Choose a video from your library</Link></main>;
  return <main>
    <h1>Video player</h1>
    <p><Link to="/library">Back to library</Link></p>
    {remaining !== null && <p>Viewing time remaining: {Math.floor(remaining / 60)} minutes {Math.floor(remaining % 60)} seconds.</p>}
    {error && <p role="alert">{error}</p>}
    {!lease && <button onClick={start} disabled={busy}>{busy ? 'Starting…' : 'Start playback'}</button>}
    {lease && <>
      <video ref={video} src={`/api/videos/${encodeURIComponent(videoId)}/stream?playback_id=${encodeURIComponent(lease)}`} controls preload="metadata"
        onPlaying={() => report(true)} onPause={() => report(false)} onWaiting={() => report(false)}
        onSeeking={() => report(false)} onEnded={() => report(false)}
        onError={() => halt('Video could not be loaded. Your session or playback grant may have expired, or this format may not be supported.')} />
      <p>Paused and buffering time does not use your allowance. Only one player can be active for your account.</p>
      <button onClick={() => halt('Playback stopped.')}>Stop playback</button>
    </>}
  </main>;
}
