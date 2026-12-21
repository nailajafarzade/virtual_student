import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TurnInput } from './TurnInput';
afterEach(cleanup);

describe('TurnInput', () => {
    it('keeps a failed message available to retry and clears it after success', async () => {
        const submit = vi.fn().mockRejectedValueOnce(new Error('AI service unavailable.')).mockResolvedValueOnce(undefined);
        render(<TurnInput onSubmitText={submit} onSubmitAudio={vi.fn()} />);
        const input = screen.getByRole('textbox', { name: 'Message to Lumi' });
        fireEvent.change(input, { target: { value: 'How many apples?' } });
        fireEvent.submit(input.closest('form')!);
        expect(await screen.findByRole('alert')).toHaveTextContent('AI service unavailable.');
        expect(input).toHaveValue('How many apples?');
        fireEvent.submit(input.closest('form')!);
        await waitFor(() => expect(input).toHaveValue(''));
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(submit).toHaveBeenCalledTimes(2);
    });

    it('blocks empty messages and repeated submissions while waiting', async () => {
        let finish!: () => void;
        const submit = vi.fn(() => new Promise<void>((resolve) => { finish = resolve; }));
        render(<TurnInput onSubmitText={submit} onSubmitAudio={vi.fn()} />);
        const input = screen.getByRole('textbox');
        const form = input.closest('form')!;
        fireEvent.submit(form);
        expect(submit).not.toHaveBeenCalled();
        fireEvent.change(input, { target: { value: 'Hello Lumi' } });
        fireEvent.submit(form);
        fireEvent.submit(form);
        expect(submit).toHaveBeenCalledTimes(1);
        expect(input).toBeDisabled();
        expect(screen.getByRole('status')).toHaveTextContent('Waiting');
        await act(async () => finish());
        expect(input).toBeEnabled();
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });
});
