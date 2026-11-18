import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ArrowIcon } from "../home/components/primitives";
import { AuthField, AuthSelect, PasswordChecklist, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { CheckEmail } from "./CheckEmail";
import {
  fetchOrganizationTypes,
  fetchTermsVersion,
  messageOf,
  previewOrganizationInvitation,
  register,
  takeTokenFromHash,
  type OrganizationInvitationPreview,
  type OrganizationType,
} from "./api";
import type { LoginLocationState } from "./LoginPage";
import {
  emailError,
  fullNameError,
  newPasswordError,
  phoneError,
  requiredError,
} from "./validation";

type FieldName =
  | "organizationName"
  | "organizationType"
  | "fullName"
  | "email"
  | "phone"
  | "password";
type Values = Record<FieldName, string>;
type Errors = Partial<Record<FieldName | "terms", string | undefined>>;

const empty: Values = {
  organizationName: "",
  organizationType: "",
  fullName: "",
  email: "",
  phone: "",
  password: "",
};

/** Shown until the API answers, and if it cannot be reached. The API holds the real list. */
const fallbackTypes: OrganizationType[] = [
  { value: "hospital", label: "Hospital", medical: true },
  { value: "clinic", label: "Clinic", medical: true },
  { value: "healthcare_group", label: "Healthcare Group", medical: true },
  { value: "private_practice", label: "Private Practice", medical: true },
  { value: "dme_provider", label: "DME Provider", medical: true },
  { value: "other_healthcare", label: "Other Healthcare Organization", medical: true },
  { value: "business", label: "Business (non-medical)", medical: false },
];

/**
 * An invitation from Connect Answer staff arrives as `/register#invite=...`. It is read
 * once per page load and taken out of the address bar.
 */
let pageInvite: { token: string; preview: Promise<OrganizationInvitationPreview> | null } | undefined;

function inviteForThisPage(): NonNullable<typeof pageInvite> {
  if (!pageInvite) {
    const token = takeTokenFromHash("invite");
    pageInvite = { token, preview: token ? previewOrganizationInvitation(token) : null };
  }
  return pageInvite;
}

function validate(values: Values, accepted: boolean): Errors {
  return {
    organizationName: requiredError(values.organizationName, "Enter your organization's name."),
    organizationType: requiredError(values.organizationType, "Choose an organization type."),
    fullName: fullNameError(values.fullName),
    email: emailError(values.email),
    phone: phoneError(values.phone),
    password: newPasswordError(values.password),
    terms: accepted ? undefined : "Accept the terms to register.",
  };
}

export function RegisterPage() {
  const formRef = useRef<HTMLFormElement>(null);
  const [values, setValues] = useState<Values>(empty);
  const [accepted, setAccepted] = useState(false);
  const [errors, setErrors] = useState<Errors>({});
  const [types, setTypes] = useState<OrganizationType[]>(fallbackTypes);
  const [termsVersion, setTermsVersion] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [sentTo, setSentTo] = useState("");
  const navigate = useNavigate();
  const [invite] = useState(inviteForThisPage);
  const [invited, setInvited] = useState(false);

  useEffect(() => {
    let current = true;
    invite.preview?.then(
      (found) => {
        if (!current) return;
        setInvited(true);
        setValues((existing) => ({
          ...existing,
          organizationName: found.organization_name,
          organizationType: found.organization_type,
          email: found.email,
        }));
      },
      () => {
        if (current) {
          setNotice(
            "That invitation link isn't valid any more. You can still register here, and we'll verify your email.",
          );
        }
      },
    );
    fetchOrganizationTypes()
      .then((found) => {
        if (current && found.length > 0) setTypes(found);
      })
      .catch(() => undefined);
    fetchTermsVersion()
      .then((version) => {
        if (current) setTermsVersion(version);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [invite]);

  const bind = (name: FieldName) => ({
    name,
    value: values[name],
    error: errors[name],
    onChange: (event: { target: { value: string } }) => {
      setValues((existing) => ({ ...existing, [name]: event.target.value }));
      setErrors((existing) => ({ ...existing, [name]: undefined }));
    },
  });

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setNotice("");
    const found = validate(values, accepted);
    setErrors(found);
    if (Object.values(found).some(Boolean)) {
      requestAnimationFrame(() =>
        formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
      );
      return;
    }
    setBusy(true);
    try {
      const version = termsVersion || (await fetchTermsVersion());
      const email = values.email.trim();
      const result = await register({
        invitationToken: invited ? invite.token : "",
        organizationName: values.organizationName.trim(),
        organizationType: values.organizationType,
        fullName: values.fullName.trim(),
        email,
        phone: values.phone.trim(),
        password: values.password,
        acceptTerms: accepted,
        termsVersion: version,
      });
      if (result.verified) {
        const state: LoginLocationState = {
          notice: "Your organization is registered. Sign in to set it up.",
        };
        void navigate("/login", { replace: true, state });
        return;
      }
      setSentTo(email);
    } catch (error) {
      setNotice(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  if (sentTo) {
    return (
      <AuthLayout title="Check your email">
        <CheckEmail email={sentTo} />
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Create account">
      <header className="auth-head">
        <p className="eyebrow">
          {invited ? "You're invited · Quick registration" : "Step 1 of 2 · Quick registration"}
        </p>
        <h1>
          Create your <em>organization account.</em>
        </h1>
        <p className="auth-sub">
          Six fields now. You add the rest after you sign in. Please don&apos;t enter patient
          information.
        </p>
      </header>

      <form className="auth-form" ref={formRef} onSubmit={submit} noValidate>
        <AuthField
          id="register-organization"
          label="Organization / company name"
          autoComplete="organization"
          {...bind("organizationName")}
        />
        <AuthSelect
          id="register-type"
          label="Organization type"
          placeholder="Choose a type"
          options={types}
          {...bind("organizationType")}
        />
        <AuthField
          id="register-name"
          label="Administrator full name"
          autoComplete="name"
          {...bind("fullName")}
        />
        <AuthField
          id="register-email"
          type="email"
          label="Business email address"
          autoComplete="email"
          inputMode="email"
          hint={
            invited
              ? "Your invitation was sent to this address, so it can't be changed here."
              : "You sign in with this address. We send a verification link to it."
          }
          readOnly={invited}
          {...bind("email")}
        />
        <AuthField
          id="register-phone"
          type="tel"
          label="Contact phone number"
          autoComplete="tel"
          inputMode="tel"
          placeholder="(555) 123-4567"
          {...bind("phone")}
        />
        <PasswordField
          id="register-password"
          label="Password"
          autoComplete="new-password"
          {...bind("password")}
        />
        <PasswordChecklist password={values.password} />

        <div className="auth-consent" data-invalid={errors.terms ? "true" : undefined}>
          <label htmlFor="register-terms">
            <input
              id="register-terms"
              type="checkbox"
              checked={accepted}
              aria-invalid={errors.terms ? true : undefined}
              aria-describedby={errors.terms ? "register-terms-error" : undefined}
              onChange={(event) => {
                setAccepted(event.target.checked);
                setErrors((existing) => ({ ...existing, terms: undefined }));
              }}
            />
            <span>I agree to the Terms of Service and Privacy Policy.</span>
          </label>
          {errors.terms ? (
            <p className="auth-error" id="register-terms-error">
              {errors.terms}
            </p>
          ) : null}
        </div>

        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Registering..." : "Register organization"}
          {busy ? null : <ArrowIcon />}
        </button>
        <p className="auth-notice" role="status">
          {notice}
        </p>
      </form>

      <p className="auth-switch">
        Already registered? <Link to="/login">Sign in</Link>
      </p>
    </AuthLayout>
  );
}
