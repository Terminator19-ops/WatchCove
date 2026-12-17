import test from 'node:test';
import assert from 'node:assert/strict';
import { createPlaybackClient } from './playback-client.js';

test('serializes transitions and stops after the final heartbeat', async () => {
  const calls = [];
  const client = createPlaybackClient(async (path, options) => {
    calls.push([path, options.method, options.body]);
    await new Promise(resolve => setTimeout(resolve, 2));
    return { remaining_seconds: 10 };
  }, 'lease');
  await Promise.all([client.report(true), client.report(false), client.stop()]);
  assert.deepEqual(calls.map(call => call[1]), ['POST', 'POST', 'DELETE']);
  assert.deepEqual(calls.slice(0, 2).map(call => call[2].playing), [true, false]);
  await client.report(true);
  assert.equal(calls.length, 3);
});

test('failure does not prevent final stop', async () => {
  const calls = [];
  const client = createPlaybackClient(async (path, options) => {
    calls.push(options.method);
    if (options.method === 'POST') throw new Error('expired');
  }, 'lease');
  await assert.rejects(client.report(true));
  await client.stop();
  assert.deepEqual(calls, ['POST', 'DELETE']);
});
