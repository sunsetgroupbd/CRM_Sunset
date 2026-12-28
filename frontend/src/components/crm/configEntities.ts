import type { ResourceField } from "@/components/settings/ResourcePage";

/**
 * Describes every CRM master list that is edited through the generic
 * /crm/settings/[entity] screen. The slug matches the API path
 * /crm/config/{slug}. Teams are built from the G.L / C.O / T.L chain on People.
 */

export type ConfigColumnKind = "text" | "percent" | "number" | "money" | "stage" | "source" | "formId" | "date";

export interface ConfigColumn {
  key: string;
  header: string;
  kind?: ConfigColumnKind;
  sortable?: boolean;
}

export interface ConfigEntity {
  slug: string;
  group: "pipeline" | "lead" | "visit";
  title: string;
  /** Singular, used in buttons ("Add Lead source"). */
  itemLabel: string;
  summary: string;
  fields: ResourceField[];
  columns: ConfigColumn[];
  emptyTitle: string;
  searchPlaceholder: string;
}

const nameField = (label: string, placeholder: string): ResourceField => ({
  name: "name",
  label,
  type: "text",
  required: true,
  placeholder,
});

const descriptionField: ResourceField = {
  name: "description",
  label: "Description",
  type: "textarea",
  colSpan: 2,
  omitIfBlank: true,
  };

const orderField: ResourceField = {
  name: "sort_order",
  label: "Display order",
  type: "number",
  required: true,
  defaultValue: 0,
  min: 0,
  };

const activeField: ResourceField = {
  name: "is_active",
  label: "Active",
  type: "checkbox",
  defaultValue: true,
  };

const simpleColumns: ConfigColumn[] = [
  { key: "name", header: "Name", sortable: true },
  { key: "description", header: "Description" },
  { key: "sort_order", header: "Order", kind: "number", sortable: true },
];

function simple(
  slug: string,
  group: ConfigEntity["group"],
  title: string,
  itemLabel: string,
  summary: string,
  namePlaceholder: string,
): ConfigEntity {
  return {
    slug,
    group,
    title,
    itemLabel,
    summary,
    fields: [nameField(`${itemLabel} name`, namePlaceholder), descriptionField, orderField, activeField],
    columns: simpleColumns,
    emptyTitle: `No ${title.toLowerCase()} found`,
    searchPlaceholder: `Search ${title.toLowerCase()}…`,
  };
}

export const configEntities: ConfigEntity[] = [
  {
    slug: "lead-stages",
    group: "pipeline",
    title: "Lead Stages",
    itemLabel: "Lead stage",
    summary: "Pipeline steps and sale probability.",
    fields: [
      nameField("Stage name", "Token"),
      {
        name: "probability",
        label: "Sales probability (%)",
        type: "number",
        required: true,
        defaultValue: 0,
        min: 0,
        max: 100,
        helper: "0 to 100.",
      },
      {
        name: "funnel_order",
        label: "Funnel position",
        type: "number",
        min: 1,
        helper: "Leave empty to exclude from the funnel.",
      },
      orderField,
      { ...descriptionField },
      activeField,
    ],
    columns: [
      { key: "name", header: "Stage", sortable: true },
      { key: "probability", header: "Probability", kind: "percent", sortable: true },
      { key: "funnel_order", header: "Funnel position", kind: "number", sortable: true },
      { key: "sort_order", header: "Order", kind: "number", sortable: true },
    ],
    emptyTitle: "No lead stages found",
    searchPlaceholder: "Search stages…",
  },
  {
    slug: "communication-statuses",
    group: "pipeline",
    title: "Communication Statuses",
    itemLabel: "Communication status",
    summary: "Call and message outcomes.",
    fields: [
      nameField("Status name", "Call Back Later"),
      {
        name: "mapped_stage_id",
        label: "Move the lead to this stage",
        type: "select",
        optionsFrom: { endpoint: "/crm/config/lead-stages/options", emptyLabel: "Do not change the stage" },
        helper: "Moves the lead to this stage.",
      },
      orderField,
      descriptionField,
      activeField,
    ],
    columns: [
      { key: "name", header: "Status", sortable: true },
      { key: "mapped_stage_name", header: "Moves lead to", kind: "stage" },
      { key: "sort_order", header: "Order", kind: "number", sortable: true },
    ],
    emptyTitle: "No statuses found",
    searchPlaceholder: "Search statuses…",
  },
  simple(
    "lead-categories",
    "pipeline",
    "Lead Categories",
    "Lead category",
    "Hot, warm or cold.",
    "Hot",
  ),
  simple(
    "lead-sources",
    "pipeline",
    "Lead Sources",
    "Lead source",
    "Where leads come from.",
    "Walk-in",
  ),
  {
    slug: "campaigns",
    group: "pipeline",
    title: "Fair campaign name",
    itemLabel: "Campaign",
    summary: "Campaigns and Facebook forms.",
    fields: [
      nameField("Campaign name", "Eid Offer 2026"),
      {
        name: "source_id",
        label: "Lead source",
        type: "select",
        optionsFrom: { endpoint: "/crm/config/lead-sources/options", emptyLabel: "No source" },
      },
      {
        name: "facebook_form_id",
        label: "Facebook Form ID",
        type: "text",
        omitIfBlank: true,
        placeholder: "e.g. 1234567890",
        helper: "One active campaign per form.",
      },
      {
        name: "start_date",
        label: "Start date",
        type: "date",
      },
      {
        name: "end_date",
        label: "End date",
        type: "date",
        validate: (value, form) => {
          const start = String(form.start_date ?? "");
          const end = String(value ?? "");
          if (start && end && end < start) return "End date must be on or after the start date.";
          return null;
        },
      },
      orderField,
      descriptionField,
      activeField,
    ],
    columns: [
      { key: "name", header: "Campaign", sortable: true },
      { key: "source_name", header: "Source", kind: "source" },
      { key: "facebook_form_id", header: "Facebook Form ID", kind: "formId" },
      { key: "start_date", header: "Start date", kind: "date" },
      { key: "end_date", header: "End date", kind: "date" },
      { key: "sort_order", header: "Order", kind: "number", sortable: true },
    ],
    emptyTitle: "No campaigns found",
    searchPlaceholder: "Search campaigns…",
  },
  simple("professions", "lead", "Professions", "Profession", "Lead occupations.", "Engineer"),
  simple("areas", "lead", "Areas", "Area", "Areas of interest.", "Dhanmondi"),
  simple(
    "projects",
    "lead",
    "Interested Projects",
    "Project",
    "Projects leads can pick.",
    "Sunset Green Valley",
  ),
  {
    slug: "price-ranges",
    group: "lead",
    title: "Price Ranges",
    itemLabel: "Price range",
    summary: "Budget bands.",
    fields: [
      nameField("Range name", "50-80 Lakh"),
      {
        name: "min_amount",
        label: "Minimum amount (BDT)",
        type: "number",
        defaultValue: 0,
        min: 0,
        step: 1,
      },
      {
        name: "max_amount",
        label: "Maximum amount (BDT)",
        type: "number",
        defaultValue: 0,
        min: 0,
        step: 1,
        helper: "0 means no upper limit.",
      },
      orderField,
      activeField,
    ],
    columns: [
      { key: "name", header: "Range", sortable: true },
      { key: "min_amount", header: "Minimum", kind: "money" },
      { key: "max_amount", header: "Maximum", kind: "money" },
      { key: "sort_order", header: "Order", kind: "number", sortable: true },
    ],
    emptyTitle: "No price ranges found",
    searchPlaceholder: "Search price ranges…",
  },
  simple(
    "requirement-types",
    "lead",
    "Requirement Types",
    "Requirement type",
    "Flat, land and more.",
    "Flat",
  ),
  simple("offers", "lead", "Offers", "Offer", "Discounts and offers.", "10% Discount"),
  simple(
    "visit-places",
    "visit",
    "Visit Places",
    "Visit place",
    "Where visits take place.",
    "Project Site",
  ),
  simple(
    "visit-statuses",
    "visit",
    "Visit Statuses",
    "Visit status",
    "Visit outcomes.",
    "Scheduled",
  ),
  simple(
    "task-types",
    "visit",
    "Task Types",
    "Task type",
    "Kinds of lead tasks.",
    "Document Collection",
  ),
];

export const configGroups: { key: ConfigEntity["group"]; title: string; description: string }[] = [
  { key: "pipeline", title: "Lead pipeline", description: "Stages, statuses and sources." },
  { key: "lead", title: "Lead details", description: "Lead form lists." },
  { key: "visit", title: "Visits and tasks", description: "Places, statuses and tasks." },
];

export function findConfigEntity(slug: string): ConfigEntity | undefined {
  return configEntities.find((entity) => entity.slug === slug);
}
