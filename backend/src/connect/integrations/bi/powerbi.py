"""Power BI reports, embedded for the organization's people ("app owns data").

Written against the published REST APIs: a service principal signs in with client
credentials at `login.microsoftonline.com/{tenant}/oauth2/v2.0/token` (scope
`https://analysis.windows.net/powerbi/api/.default`), lists the workspace's reports
(`GET /v1.0/myorg/groups/{workspace}/reports`) and asks for a view-only embed token for
one report (`POST .../reports/{id}/GenerateToken`). Needs the owner's Power BI account
(an Entra app with access to one workspace); never called in tests.

`FakeBiReports` stands in locally: two made-up reports and a token that embeds nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from connect.integrations.ports import BiEmbed, BiReport, NotConnected, OutsideSystemError

API = "https://api.powerbi.com/v1.0/myorg"
SCOPE = "https://analysis.windows.net/powerbi/api/.default"


class PowerBiReports:
    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        workspace_id: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._tenant = tenant_id
        self._client = client_id
        self._secret = client_secret
        self._workspace = workspace_id
        self._transport = transport

    @property
    def configured(self) -> bool:
        return all((self._tenant, self._client, self._secret, self._workspace))

    def _token(self, http: httpx.Client) -> str:
        try:
            response = http.post(
                f"https://login.microsoftonline.com/{self._tenant}/oauth2/v2.0/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client,
                    "client_secret": self._secret,
                    "scope": SCOPE,
                },
            )
        except httpx.HTTPError as error:
            raise OutsideSystemError("Power BI sign-in did not answer") from error
        if response.status_code != 200:
            raise OutsideSystemError(f"Power BI sign-in answered {response.status_code}")
        return str(response.json()["access_token"])

    def _http(self) -> httpx.Client:
        if not self.configured:
            raise NotConnected("Power BI is not set up")
        return httpx.Client(timeout=20, transport=self._transport)

    def reports(self) -> list[BiReport]:
        with self._http() as http:
            token = self._token(http)
            response = http.get(
                f"{API}/groups/{self._workspace}/reports",
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code != 200:
                raise OutsideSystemError(f"Power BI answered {response.status_code}")
            return [
                BiReport(report_id=str(row["id"]), name=str(row.get("name", "")))
                for row in response.json().get("value", [])
            ]

    def embed(self, report_id: str, *, viewer: str) -> BiEmbed:
        with self._http() as http:
            token = self._token(http)
            headers = {"Authorization": f"Bearer {token}"}
            found = http.get(f"{API}/groups/{self._workspace}/reports/{report_id}", headers=headers)
            if found.status_code != 200:
                raise OutsideSystemError(f"Power BI answered {found.status_code}")
            made = http.post(
                f"{API}/groups/{self._workspace}/reports/{report_id}/GenerateToken",
                headers=headers,
                json={"accessLevel": "View"},
            )
            if made.status_code != 200:
                raise OutsideSystemError(f"Power BI answered {made.status_code}")
            body = made.json()
            expires = datetime.fromisoformat(str(body["expiration"]).replace("Z", "+00:00"))
            return BiEmbed(
                report_id=report_id,
                embed_url=str(found.json()["embedUrl"]),
                token=str(body["token"]),
                expires_at=expires,
            )


class FakeBiReports:
    REPORTS = (
        BiReport("00000000-0000-4000-8000-0000000000b1", "Example sales overview"),
        BiReport("00000000-0000-4000-8000-0000000000b2", "Example work queue trends"),
    )

    def reports(self) -> list[BiReport]:
        return list(self.REPORTS)

    def embed(self, report_id: str, *, viewer: str) -> BiEmbed:
        if all(report.report_id != report_id for report in self.REPORTS):
            raise OutsideSystemError("that report is not in the workspace")
        return BiEmbed(
            report_id=report_id,
            embed_url="about:blank",
            token="local-test-token",
            expires_at=datetime.now(UTC) + timedelta(minutes=60),
        )
