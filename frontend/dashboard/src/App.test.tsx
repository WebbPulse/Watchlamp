import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('App', () => {
  it('renders the Watchlamp dashboard heading', () => {
    render(<App />);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'Watchlamp'
    );
    expect(screen.getByTestId('page-dashboard')).toBeInTheDocument();
  });
});
