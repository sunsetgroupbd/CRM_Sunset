import { redirect } from "next/navigation";

/** Employees and users are one screen now: People. */
export default function EmployeesPage() {
  redirect("/settings/users");
}
