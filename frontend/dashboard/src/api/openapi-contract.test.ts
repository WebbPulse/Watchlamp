import { describe, expect, it } from 'vitest';
import { z } from 'zod';

import openapi from '../../../../backend/openapi.json';
import { INCIDENT_ROUTES } from '../incidents/api';
import {
  incidentCreateSchema,
  incidentPageSchema,
  incidentSchema,
  incidentUpdateCreateSchema,
  incidentUpdatePageSchema,
  incidentUpdateSchema,
  postedUpdateSchema,
} from '../incidents/schemas';
import { MAINTENANCE_ROUTES } from '../maintenance/api';
import {
  maintenanceCreateSchema,
  maintenancePageSchema,
  maintenanceUpdateSchema,
  maintenanceWindowSchema,
} from '../maintenance/schemas';
import { MONITOR_CHANGE_ROUTES } from '../monitors/api';
import { monitorCreateSchema, monitorUpdateSchema } from '../monitors/schemas';
import { ALERT_ROUTES } from '../alerts/api';
import {
  alertSinkListSchema,
  alertSinkSchema,
  emailAlertSinkSchema,
  recipientStateSchema,
} from '../alerts/schemas';
import { API_ROUTES } from './client';
import {
  checkConfigSchema,
  customDomainStatusSchema,
  dnsRecordSchema,
  jsonPathAssertionSchema,
  keywordAssertionSchema,
  monitorPageSchema,
  monitorSchema,
  pageComponentSchema,
  pageThemeSchema,
  statusPageDetailSchema,
  statusPageListSchema,
  statusPageSchema,
  statusRangeSchema,
} from './schemas';
import { STATUS_PAGE_ROUTES } from './statusPages';

/** The shape of one OpenAPI component the drift test reads. */
const componentShape = z.object({
  properties: z.record(z.string(), z.unknown()),
  required: z.array(z.string()).optional(),
});

/** The parts of the OpenAPI document the drift test reads. */
const documentShape = z.object({
  paths: z.record(z.string(), z.record(z.string(), z.unknown())),
  components: z.object({ schemas: z.record(z.string(), z.unknown()) }),
});

const document = documentShape.parse(openapi);

/** Fields the dashboard reads ahead of the API, with the ticket adding them. */
const AHEAD_OF_API: Readonly<Record<string, readonly string[]>> = {};

/**
 * Reads one component's property names and required names.
 *
 * @param name - The component's name in the document.
 * @returns The sorted property and required names.
 */
function backendShape(name: string) {
  const component = componentShape.parse(document.components.schemas[name]);
  return {
    properties: Object.keys(component.properties).sort(),
    required: [...(component.required ?? [])].sort(),
  };
}

/**
 * Reads the property names and required names of a dashboard schema as the
 * wire sees it, where defaulted fields are optional.
 *
 * @param schema - The dashboard schema.
 * @param ahead - Fields read ahead of the API, left out of the comparison.
 * @returns The sorted property and required names.
 */
function dashboardShape(schema: z.ZodType, ahead: readonly string[]) {
  const json = componentShape.parse(z.toJSONSchema(schema, { io: 'input' }));
  return {
    properties: Object.keys(json.properties)
      .filter((key) => !ahead.includes(key))
      .sort(),
    required: [...(json.required ?? [])].sort(),
  };
}

describe('the dashboard schemas match backend/openapi.json', () => {
  it.each([
    ['Monitor', monitorSchema],
    ['MonitorPage', monitorPageSchema],
    ['MonitorCreate', monitorCreateSchema],
    ['MonitorUpdate', monitorUpdateSchema],
    ['CheckConfig', checkConfigSchema],
    ['StatusRange', statusRangeSchema],
    ['KeywordAssertion', keywordAssertionSchema],
    ['JsonPathAssertion', jsonPathAssertionSchema],
    ['PageComponent', pageComponentSchema],
    ['Theme', pageThemeSchema],
    ['StatusPage', statusPageSchema],
    ['StatusPageDetail', statusPageDetailSchema],
    ['CustomDomainStatus', customDomainStatusSchema],
    ['DnsRecord', dnsRecordSchema],
    ['StatusPagePage', statusPageListSchema],
    ['MaintenanceWindow', maintenanceWindowSchema],
    ['MaintenancePage', maintenancePageSchema],
    ['MaintenanceCreate', maintenanceCreateSchema],
    ['MaintenanceUpdate', maintenanceUpdateSchema],
    ['Incident', incidentSchema],
    ['IncidentCreate', incidentCreateSchema],
    ['IncidentPage', incidentPageSchema],
    ['IncidentUpdate', incidentUpdateSchema],
    ['IncidentUpdatePage', incidentUpdatePageSchema],
    ['IncidentUpdateCreate', incidentUpdateCreateSchema],
    ['PostedUpdate', postedUpdateSchema],
    ['AlertSink', alertSinkSchema],
    ['EmailAlertSink', emailAlertSinkSchema],
    ['AlertSinkList', alertSinkListSchema],
    ['RecipientState', recipientStateSchema],
  ] as const)('%s', (name, schema) => {
    expect(dashboardShape(schema, AHEAD_OF_API[name] ?? [])).toEqual(
      backendShape(name)
    );
  });

  it.each(
    Object.entries({
      ...API_ROUTES,
      ...MONITOR_CHANGE_ROUTES,
      ...ALERT_ROUTES,
      ...STATUS_PAGE_ROUTES,
      ...MAINTENANCE_ROUTES,
      ...INCIDENT_ROUTES,
    })
  )('the API serves the %s route', (_name, route) => {
    expect(Object.keys(document.paths[route.path] ?? {})).toContain(
      route.method
    );
  });
});
