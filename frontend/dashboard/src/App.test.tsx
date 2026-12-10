import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('App', () => {
  it('renders the Watchlamp dashboard heading', () => {
    render(<App apiBaseUrl="https://api.example.test" />);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'Watchlamp'
    );
    expect(screen.getByTestId('page-dashboard')).toBeInTheDocument();
  });

  it('binds the shell to the API it was built for', () => {
    render(<App apiBaseUrl="https://api.example.test" />);

    expect(screen.getByTestId('page-dashboard')).toHaveAttribute(
      'data-api-base-url',
      'https://api.example.test'
    );
  });
});
