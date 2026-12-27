import {
  Activity,
  BarChart3,
  CalendarCheck,
  ChartLine,
  ArrowLeftRight,
  Contact,
  Facebook,
  Gauge,
  Handshake,
  LayoutDashboard,
  MapPin,
  MessageSquare,
  Settings,
  Trash2,
  Upload,
  UserRoundCheck,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Permission group needed to see the item. */
  group?: string;
  /** Heading the item is listed under in the sidebar. */
  section?: string;
  settings?: boolean;
  /** Extra path prefixes that also mark this item active. */
  match?: string[];
}

export const mainNav: NavItem[] = [
  { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard },
  { label: "Leads", href: "/crm/leads", icon: Contact, group: "crm", section: "Sales" },
  { label: "Follow-ups", href: "/crm/follow-ups", icon: CalendarCheck, group: "crm", section: "Sales" },
  { label: "Visits", href: "/crm/visits", icon: MapPin, group: "crm", section: "Sales" },
  { label: "Meetings", href: "/crm/meetings", icon: Handshake, group: "crm", section: "Sales" },
  { label: "Customers", href: "/crm/customers", icon: UserRoundCheck, group: "crm", section: "Sales" },
  { label: "Team Workload", href: "/crm/workload", icon: Gauge, group: "crm", section: "Sales" },
  { label: "Facebook Leads", href: "/crm/facebook", icon: Facebook, group: "crm_facebook", section: "Marketing" },
  { label: "SMS", href: "/crm/sms", icon: MessageSquare, group: "crm", section: "Marketing" },
  { label: "Import", href: "/crm/imports", icon: Upload, group: "crm_import", section: "Marketing" },
  { label: "Reports", href: "/crm/reports", icon: BarChart3, group: "crm_reports", section: "Manage" },
  { label: "Analytics", href: "/crm/analytics", icon: ChartLine, group: "crm_reports", section: "Manage" },
  { label: "Transfers", href: "/crm/transfers", icon: ArrowLeftRight, group: "crm", section: "Manage" },
  { label: "Sales Activity", href: "/crm/sales-activity", icon: Activity, group: "crm", section: "Manage" },
  { label: "Junk Leads", href: "/crm/junk", icon: Trash2, group: "crm", section: "Manage" },
  { label: "Settings", href: "/settings", icon: Settings, settings: true, section: "Manage", match: ["/crm/settings"] },
];

export interface SettingsItem {
  label: string;
  href: string;
  description: string;
  group?: string;
}


export const settingsGroups: { title: string; items: SettingsItem[] }[] = [
  {
    title: "CRM",
    items: [
      { label: "CRM Setup", href: "/crm/settings", description: "Stages, statuses, teams.", group: "crm_config" },
    ],
  },
  {
    title: "Organisation",
    items: [
      { label: "Branches", href: "/settings/branches", description: "Offices and operating locations.", group: "settings" },
      { label: "Departments", href: "/settings/departments", description: "Departments used by employees.", group: "settings" },
      { label: "Designations", href: "/settings/designations", description: "Job titles and department mapping.", group: "settings" },
    ],
  },
  {
    title: "People and access",
    items: [
      { label: "Employees", href: "/settings/employees", description: "Employee records and basic salary.", group: "hrm" },
      { label: "Users", href: "/settings/users", description: "Login accounts linked to employees and roles.", group: "user_management" },
      { label: "Roles & Permissions", href: "/settings/roles", description: "View All, View, Edit and Delete per module.", group: "roles_permissions" },
      { label: "Approval Layers", href: "/settings/approvals", description: "Who approves each document and in what order.", group: "approvals" },
    ],
  },
  {
    title: "System setup",
    items: [
      { label: "Modules", href: "/settings/modules", description: "Turn modules on or off as they are rolled out.", group: "settings" },
      { label: "SMS Templates", href: "/settings/sms-templates", description: "Ready-to-use message templates.", group: "settings" },
      { label: "Integrations", href: "/settings/integrations", description: "SMS, Facebook and email connections.", group: "integrations" },
    ],
  },
  {
    title: "Monitoring",
    items: [
      { label: "Audit Log", href: "/settings/audit-logs", description: "A read-only history of changes.", group: "audit_logs" },
      { label: "Notifications", href: "/settings/notifications", description: "In-app alerts for your account." },
      { label: "Import Jobs", href: "/settings/import-jobs", description: "Excel import history and row errors.", group: "settings" },
    ],
  },
];
