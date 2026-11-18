import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AcceptInvitePage } from "../features/auth/AcceptInvitePage";
import { ForgotPasswordPage } from "../features/auth/ForgotPasswordPage";
import { LoginPage } from "../features/auth/LoginPage";
import { RegisterPage } from "../features/auth/RegisterPage";
import { ResetPasswordPage } from "../features/auth/ResetPasswordPage";
import { VerifyEmailPage } from "../features/auth/VerifyEmailPage";
import { HomePage } from "../features/home/HomePage";
import {
  CompanyPage,
  CustomersPage,
  EmployeesPage,
  PlatformPage,
} from "../features/home/pages";
import { AuditPage } from "../features/admin/AuditPage";
import { BillingPage as StaffBillingPage } from "../features/admin/BillingPage";
import { ModuleAccessPage } from "../features/admin/ModuleAccessPage";
import { NotificationsPage } from "../features/admin/NotificationsPage";
import { OrganizationInvitationsPage } from "../features/admin/OrganizationInvitationsPage";
import { RolesPage } from "../features/admin/RolesPage";
import { StaffArea } from "../features/admin/StaffArea";
import { TenantDetailPage } from "../features/admin/TenantDetailPage";
import { TenantsListPage } from "../features/admin/TenantsListPage";
import { EmployeesPage as HireEmployeesPage } from "../features/employees/EmployeesPage";
import { SamPage } from "../features/sam/SamPage";
import { BranchesPage } from "../features/workspace/BranchesPage";
import { OnboardingPage } from "../features/workspace/OnboardingPage";
import { ProfilePage } from "../features/workspace/ProfilePage";
import { BillingPage } from "../features/workspace/BillingPage";
import { UsersPage } from "../features/workspace/UsersPage";
import { WorkspaceHome } from "../features/workspace/WorkspaceHome";
import { AreaLayout } from "./layouts/AreaLayout";
import { RequireSession } from "./RequireSession";

export function AppRouter() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/platform" element={<PlatformPage />} />
        <Route path="/ai-employees" element={<EmployeesPage />} />
        <Route path="/customers" element={<CustomersPage />} />
        <Route path="/company" element={<CompanyPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/verify-email" element={<VerifyEmailPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route path="/accept-invite" element={<AcceptInvitePage />} />
        <Route element={<RequireSession />}>
          <Route path="/app" element={<AreaLayout />}>
            <Route index element={<WorkspaceHome />} />
            <Route path="setup" element={<OnboardingPage />} />
            <Route path="employees" element={<HireEmployeesPage />} />
            <Route path="profile" element={<ProfilePage />} />
            <Route path="branches" element={<BranchesPage />} />
            <Route path="users" element={<UsersPage />} />
            <Route path="billing" element={<BillingPage />} />
            <Route path="sam" element={<SamPage />} />
          </Route>
        </Route>
        <Route path="/admin" element={<StaffArea />}>
          <Route index element={<TenantsListPage />} />
          <Route path="tenants/:tenantId" element={<TenantDetailPage />} />
          <Route path="invitations" element={<OrganizationInvitationsPage />} />
          <Route path="notifications" element={<NotificationsPage />} />
          <Route path="modules" element={<ModuleAccessPage />} />
          <Route path="billing" element={<StaffBillingPage />} />
          <Route path="roles" element={<RolesPage />} />
          <Route path="audit" element={<AuditPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
