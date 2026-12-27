import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { statusFixture } from './fixtures';
import { StatusView } from './StatusView';

/**
 * Renders the fixture and returns the API component's day buttons.
 *
 * @returns The 90 day buttons, oldest first.
 */
function apiDays(): HTMLElement[] {
  render(<StatusView document={statusFixture()} />);
  return within(screen.getByTestId('component-mon-api')).getAllByRole('button');
}

/**
 * Reads a day button by its index, failing when it is missing.
 *
 * @param days - The day buttons.
 * @param index - The index.
 * @returns The button.
 */
function day(days: HTMLElement[], index: number): HTMLElement {
  const found = days[index];
  if (found === undefined) {
    throw new Error(`No day at ${index}.`);
  }
  return found;
}

describe('day detail', () => {
  it('shows nothing until a day is chosen', () => {
    apiDays();

    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('shows the date, uptime and incidents of a focused day', () => {
    const days = apiDays();

    fireEvent.focus(day(days, 89));

    const detail = screen.getByTestId('day-detail-mon-api');
    expect(detail).toHaveRole('tooltip');
    expect(detail).toHaveTextContent('98.50% uptime');
    expect(detail).toHaveTextContent('Elevated API errors');
    expect(within(detail).getByRole('time')).toHaveAttribute(
      'datetime',
      '2026-12-09'
    );
    expect(day(days, 89)).toHaveAccessibleDescription(/Elevated API errors/);
  });

  it('says no incidents on a clean day inside the published window', () => {
    const days = apiDays();

    fireEvent.mouseEnter(day(days, 88));

    const detail = screen.getByTestId('day-detail-mon-api');
    expect(detail).toHaveTextContent('100.00% uptime');
    expect(detail).toHaveTextContent('No incidents');
  });

  it('shows no data, never 100%, for a day without data', () => {
    const days = apiDays();

    fireEvent.click(day(days, 0));

    const detail = screen.getByTestId('day-detail-mon-api');
    expect(detail).toHaveTextContent('No data recorded');
    expect(detail).not.toHaveTextContent('%');
    expect(detail).toHaveTextContent('are not published on this page.');
    expect(detail).not.toHaveTextContent('No incidents');
  });

  it('keeps one day in the tab order and moves it with the arrow keys', () => {
    const days = apiDays();
    expect(days.filter((button) => button.tabIndex === 0)).toEqual([
      day(days, 89),
    ]);

    day(days, 89).focus();
    fireEvent.keyDown(day(days, 89), { key: 'ArrowLeft' });

    expect(day(days, 88)).toHaveFocus();
    expect(day(days, 88).tabIndex).toBe(0);
    expect(day(days, 89).tabIndex).toBe(-1);
    expect(screen.getByTestId('day-detail-mon-api')).toHaveTextContent(
      'No incidents'
    );

    fireEvent.keyDown(day(days, 88), { key: 'ArrowRight' });
    expect(day(days, 89)).toHaveFocus();
    fireEvent.keyDown(day(days, 89), { key: 'ArrowRight' });
    expect(day(days, 89)).toHaveFocus();

    fireEvent.keyDown(day(days, 89), { key: 'Home' });
    expect(day(days, 0)).toHaveFocus();
    fireEvent.keyDown(day(days, 0), { key: 'ArrowLeft' });
    expect(day(days, 0)).toHaveFocus();
    expect(screen.getByTestId('day-detail-mon-api')).toHaveTextContent(
      'No data recorded'
    );

    fireEvent.keyDown(day(days, 0), { key: 'End' });
    expect(day(days, 89)).toHaveFocus();
  });

  it('closes on Escape, on blur and on a tap elsewhere', () => {
    const days = apiDays();

    fireEvent.click(day(days, 89));
    fireEvent.keyDown(day(days, 89), { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).toBeNull();

    fireEvent.click(day(days, 89));
    fireEvent.pointerDown(day(days, 10));
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('tooltip')).toBeNull();

    fireEvent.focus(day(days, 89));
    fireEvent.blur(day(days, 89), { relatedTarget: document.body });
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('closes a hovered day when the pointer leaves the bars', () => {
    const days = apiDays();

    fireEvent.mouseEnter(day(days, 40));
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    fireEvent.mouseLeave(
      screen.getByRole('list', { name: 'API uptime history' })
    );

    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('shows one component detail per row, independently', () => {
    render(<StatusView document={statusFixture()} />);
    const web = within(screen.getByTestId('component-mon-web')).getAllByRole(
      'button'
    );

    fireEvent.click(day(web, 81));

    expect(screen.getByTestId('day-detail-mon-web')).toHaveTextContent(
      'Website slow'
    );
    expect(screen.queryByTestId('day-detail-mon-api')).toBeNull();
  });
});
