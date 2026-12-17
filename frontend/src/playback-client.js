export function createPlaybackClient(request, id) {
  let queue = Promise.resolve();
  let stopped = false;
  function enqueue(options) {
    const operation = queue.catch(() => {}).then(() => request(`/playback/${id}`, options));
    queue = operation;
    return operation;
  }
  return {
    report(playing) {
      return stopped ? Promise.resolve(null) : enqueue({ method: 'POST', body: { playing } });
    },
    stop() {
      if (stopped) return queue;
      stopped = true;
      return enqueue({ method: 'DELETE' });
    },
  };
}
