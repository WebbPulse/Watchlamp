import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { WatchlampApiContext } from '../../api/context';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { ComponentPicker, type ComponentPickerProps } from './ComponentPicker';

/**
 * Renders the picker on fixture monitors and waits for them.
 *
 * @param props - The props the test sets.
 */
async function renderPicker(
  props: Partial<ComponentPickerProps> = {}
): Promise<void> {
  render(
    <WatchlampApiContext value={createFixtureApi({ delayMs: 0 })}>
      <ComponentPicker selected={[]} onChange={vi.fn()} {...props} />
    </WatchlampApiContext>
  );
  await screen.findByRole('checkbox', { name: /Checkout API/ });
}

describe('ComponentPicker', () => {
  it('asks for the affected monitors without naming the kind of event', async () => {
    await renderPicker();

    expect(screen.getByText('Choose the affected monitors.')).toBeVisible();
    expect(screen.queryByText(/this work/)).not.toBeInTheDocument();
  });

  it('shows the caller’s prompt while nothing is chosen', async () => {
    await renderPicker({ prompt: 'Choose what this incident affects.' });

    expect(
      screen.getByText('Choose what this incident affects.')
    ).toBeVisible();
  });

  it('counts the choice in place of the prompt', async () => {
    await renderPicker({
      selected: ['mon_checkout_api'],
      prompt: 'Choose what this incident affects.',
    });

    expect(screen.getByText('1 selected')).toBeVisible();
    expect(
      screen.queryByText('Choose what this incident affects.')
    ).not.toBeInTheDocument();
  });
});
