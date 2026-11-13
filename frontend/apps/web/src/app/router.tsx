import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { HomePage } from "../features/home/HomePage";
import {
  CompanyPage,
  CustomersPage,
  EmployeesPage,
  PlatformPage,
} from "../features/home/pages";
import { TenantsPage } from "../features/tenants/TenantsPage";
import { AreaLayout } from "./layouts/AreaLayout";

export function AppRouter() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/platform" element={<PlatformPage />} />
        <Route path="/ai-employees" element={<EmployeesPage />} />
        <Route path="/customers" element={<CustomersPage />} />
        <Route path="/company" element={<CompanyPage />} />
        <Route path="/app" element={<AreaLayout area="client" />}>
          <Route index element={<TenantsPage mode="client" />} />
        </Route>
        <Route path="/admin" element={<AreaLayout area="staff" />}>
          <Route index element={<TenantsPage mode="staff" />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
