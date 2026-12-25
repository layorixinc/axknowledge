export type Row = {
  id: string;
  revision: number;
  deleted: boolean;
  timestamp: string;
  subject: string;
  relation: string;
  target: string;
  fact: string;
  source: string;
  actor?: {
    /** Credential name; only on changes recorded before KG-42. */
    principal?: string;
    ip: string;
    agent: string;
    client: string;
  } | null;
  operation?: string;
};
export type Summary = Pick<
  Row,
  "id" | "subject" | "relation" | "target" | "revision"
>;
export type Api = <T>(
  method: string,
  args?: Record<string, unknown>,
) => Promise<T>;
