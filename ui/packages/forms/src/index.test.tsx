import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  applyFieldErrors,
  emailSchema,
  newPasswordSchema,
  passwordChecks,
  signInSchema,
  useZodForm,
} from "./index";

describe("schemas", () => {
  it("checks a business email", () => {
    expect(emailSchema.safeParse("  name@company.com ").data).toBe("name@company.com");
    expect(emailSchema.safeParse("").error?.issues[0]?.message).toBe("Enter your business email.");
    expect(emailSchema.safeParse("nope").error?.issues[0]?.message).toMatch(/name@company.com/);
  });

  it("checks a new password against every rule", () => {
    expect(passwordChecks("short").map((check) => check.met)).toEqual([false, false, false]);
    expect(newPasswordSchema.safeParse("Abcdefghijk1").success).toBe(true);
    expect(newPasswordSchema.safeParse("abcdefghijkl").success).toBe(false);
  });

  it("requires both sign-in fields", () => {
    const result = signInSchema.safeParse({ email: "a@b.co", password: "" });
    expect(result.error?.issues[0]?.message).toBe("Enter your password.");
  });
});

function SignInForm({ onValid, serverError }: { onValid: (v: unknown) => void; serverError?: unknown }) {
  const form = useZodForm(signInSchema, { defaultValues: { email: "", password: "" } });
  const { errors } = form.formState;
  return (
    <form
      noValidate
      onSubmit={form.handleSubmit((values) => {
        if (serverError) applyFieldErrors(form, serverError);
        else onValid(values);
      })}
    >
      <label htmlFor="email">Email</label>
      <input id="email" {...form.register("email")} />
      {errors.email ? <p role="alert">{errors.email.message}</p> : null}
      <label htmlFor="password">Password</label>
      <input id="password" type="password" {...form.register("password")} />
      {errors.password ? <p role="alert">{errors.password.message}</p> : null}
      <button type="submit">Sign in</button>
    </form>
  );
}

describe("useZodForm", () => {
  it("shows schema errors and submits trimmed values", async () => {
    const onValid = vi.fn();
    render(<SignInForm onValid={onValid} />);
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your business email.")).toBeTruthy();
    expect(onValid).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: " a@b.co " } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(onValid).toHaveBeenCalledWith({ email: "a@b.co", password: "secret" }));
  });

  it("maps API field errors onto the fields", async () => {
    const serverError = { fieldErrors: [{ field: "email", code: "taken", message: "Already registered." }] };
    render(<SignInForm onValid={vi.fn()} serverError={serverError} />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Already registered.")).toBeTruthy();
  });
});
