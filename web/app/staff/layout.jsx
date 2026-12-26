import React from "react";
import StaffShell from "../../components/StaffShell";
import "./staff.css";
import "../workspace/workspace.css";

export default function StaffLayout({ children }) {
  return <StaffShell>{children}</StaffShell>;
}
