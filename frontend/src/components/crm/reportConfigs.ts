export type ReportFilterKey =
  | "user"
  | "team"
  | "source"
  | "stage"
  | "project"
  | "property_type"
  | "status"
  | "group";

export interface ReportConfig {
  slug: string;
  /** Filters shown in the filter drawer (the date range and search are always available). */
  filters: ReportFilterKey[];
  /** Default length of the date range in days. null means all dates. */
  defaultDays: number | null;
  searchPlaceholder: string;
  userLabel?: string;
  /** Options for the report-specific "group" filter. */
  groupLabel?: string;
  groupOptions?: { value: string; label: string }[];
  statusOptions?: { value: string; label: string }[];
  /** Show the "include junk leads" switch. Reports about people or calls do not need it, but it is harmless. */
  junkToggle?: boolean;
}

export const PROPERTY_TYPE_OPTIONS = ["Used", "Ready", "Ongoing", "Land Share", "Land"];

export const REPORT_CONFIGS: Record<string, ReportConfig> = {
  call: {
    slug: "call",
    filters: ["user", "team", "source", "stage"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Logged by",
    junkToggle: true,
  },
  "call-details": {
    slug: "call-details",
    filters: ["user", "team", "source", "stage"],
    defaultDays: 30,
    searchPlaceholder: "Lead, mobile or comment",
    userLabel: "Logged by",
    junkToggle: true,
  },
  "user-wise": {
    slug: "user-wise",
    filters: ["user", "team", "source", "stage"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    junkToggle: true,
  },
  "user-activity": {
    slug: "user-activity",
    filters: ["user", "team", "source", "stage", "group"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    junkToggle: true,
    groupLabel: "Show",
    groupOptions: [
      { value: "", label: "One row per user" },
      { value: "day", label: "One row per user per day" },
    ],
  },
  "source-wise": {
    slug: "source-wise",
    filters: ["user", "team", "source", "stage", "project"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: true,
  },
  funnel: {
    slug: "funnel",
    filters: ["user", "team", "source", "project"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: true,
  },
  team: {
    slug: "team",
    filters: ["team", "user", "source", "stage", "project"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    junkToggle: true,
  },
  "interested-property": {
    slug: "interested-property",
    filters: ["user", "team", "source", "stage", "project", "property_type"],
    defaultDays: 30,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: true,
  },
  requirements: {
    slug: "requirements",
    filters: ["user", "team", "source", "stage", "project", "property_type"],
    defaultDays: 30,
    searchPlaceholder: "Lead, description or pricing notes",
    userLabel: "Added by",
    junkToggle: true,
  },
  "sales-probability": {
    slug: "sales-probability",
    filters: ["user", "team", "source", "stage", "project"],
    defaultDays: null,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: false,
  },
  "property-sale": {
    slug: "property-sale",
    filters: ["user", "team", "source", "stage", "project", "property_type"],
    defaultDays: null,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: false,
  },
  missed: {
    slug: "missed",
    filters: ["user", "team", "source", "stage", "project"],
    defaultDays: null,
    searchPlaceholder: "Lead name, mobile or code",
    userLabel: "Assigned to",
    junkToggle: false,
  },
  "call-log": {
    slug: "call-log",
    filters: ["user", "team", "source", "stage", "project"],
    defaultDays: 30,
    searchPlaceholder: "Phone number, lead or notes",
    userLabel: "Called by",
    junkToggle: false,
  },
  "call-log-details": {
    slug: "call-log-details",
    filters: ["user", "team", "source", "stage", "project"],
    defaultDays: 30,
    searchPlaceholder: "Phone number, lead or notes",
    userLabel: "Called by",
    junkToggle: false,
  },
};
