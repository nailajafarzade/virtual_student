import { afterEach, describe, expect, it, vi } from 'vitest';
import { submitTextTurn } from './client';

const credentials = { email: 'teacher@example.test', password: 'test-password' };
afterEach(() => vi.unstubAllGlobals());

describe('turn requests', () => {
    it('sends the backend contract and preserves the real response', async () => {
        const turn = { id: 7, childResponseText: 'Five apples!' };
        const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(turn), { headers: { 'content-type': 'application/json' } }));
        vi.stubGlobal('fetch', fetch);
        expect(await submitTextTurn(credentials, 4, 'How many apples?')).toEqual(turn);
        const [url, options] = fetch.mock.calls[0];
        expect(url).toMatch(/\/api\/v1\/sessions\/4\/turns$/);
        expect(options.method).toBe('POST');
        expect(JSON.parse(options.body)).toEqual({ teacherUtterance: 'How many apples?' });
        expect(options.headers.get('Authorization')).toMatch(/^Basic /);
    });

    it.each([502, 503, 504])('explains AI failure with HTTP %s', async (status) => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>upstream failure</html>', { status })));
        await expect(submitTextTurn(credentials, 4, 'Hi')).rejects.toMatchObject({ status, message: expect.stringContaining('AI service') });
    });

    it('explains a network failure', async () => {
        vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
        await expect(submitTextTurn(credentials, 4, 'Hi')).rejects.toMatchObject({ status: 0, message: expect.stringContaining('Check your connection') });
    });

    it('preserves useful validation errors', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'No speech was detected.' }), { status: 422, headers: { 'content-type': 'application/json' } })));
        await expect(submitTextTurn(credentials, 4, 'Hi')).rejects.toMatchObject({ status: 422, message: 'No speech was detected.' });
    });
});
