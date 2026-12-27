import type { StatusShape } from '../../brand/StatusGlyph';
import type { BarStatus, ComponentStatus } from './status';

/** The Night Shift shape that draws each status the page shows. */
export const STATUS_SHAPES: Readonly<
  Record<ComponentStatus | BarStatus, StatusShape>
> = {
  operational: 'up',
  degraded: 'degraded',
  outage: 'down',
  maintenance: 'maintenance',
  unknown: 'unknown',
  no_data: 'unknown',
};
