import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const inv = vi.hoisted(() => ({
  fetchItems: vi.fn(),
  fetchItem: vi.fn(),
  addItem: vi.fn(),
  saveItem: vi.fn(),
  fetchLocations: vi.fn(),
  fetchFigures: vi.fn(),
  fetchMovements: vi.fn(),
  fetchSerials: vi.fn(),
  fetchTransfers: vi.fn(),
  requestTransfer: vi.fn(),
  shipTransfer: vi.fn(),
  receiveTransfer: vi.fn(),
  receive: vi.fn(),
  fetchTopItems: vi.fn(),
  fetchParLevels: vi.fn(),
  saveAssetNumbers: vi.fn(),
}));
const pay = vi.hoisted(() => ({
  fetchVendors: vi.fn(),
  fetchVendorItems: vi.fn(),
  addVendor: vi.fn(),
  fetchPos: vi.fn(),
  fetchPo: vi.fn(),
  fetchPoHistory: vi.fn(),
  savePo: vi.fn(),
  addPo: vi.fn(),
  fetchPurchases: vi.fn(),
  addPurchase: vi.fn(),
}));
const buy = vi.hoisted(() => ({
  saveVendorDetails: vi.fn(),
  fetchPoDetails: vi.fn(),
  savePoDetails: vi.fn(),
  fetchManyPoDetails: vi.fn(),
  fetchManyVendorDetails: vi.fn(),
  fetchPoDetailHistory: vi.fn(),
}));
const routes = vi.hoisted(() => ({
  fetchRoutes: vi.fn(),
  planRoute: vi.fn(),
  addTransfers: vi.fn(),
}));
const sched = vi.hoisted(() => ({
  fetchResources: vi.fn(),
}));
const work = vi.hoisted(() => ({
  fetchPeople: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchBranches: vi.fn(),
}));

vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: {
        id: "u1",
        email: "avery@example.test",
        full_name: "Avery Example",
      },
      tenants: [
        {
          id: "t1",
          name: "Example Medical",
          role: "owner",
          lifecycle_status: "active",
        },
      ],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/inventory/api", async (original) => ({
  ...(await original<typeof import("../../../features/inventory/api")>()),
  ...inv,
}));
vi.mock("../../../features/payables/api", async (original) => ({
  ...(await original<typeof import("../../../features/payables/api")>()),
  ...pay,
}));
vi.mock("../../../features/inventory/purchasing", async (original) => ({
  ...(await original<typeof import("../../../features/inventory/purchasing")>()),
  ...buy,
}));
vi.mock("../../../features/scheduling/routesApi", async (original) => ({
  ...(await original<typeof import("../../../features/scheduling/routesApi")>()),
  ...routes,
}));
vi.mock("../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../features/scheduling/api")>()),
  ...sched,
}));
vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: vi.fn().mockResolvedValue({
    lists: [
      {
        key: "transfer_type",
        options: [{ code: "RESTOCK", label: "Restock", active: true }],
      },
      {
        key: "product_group",
        options: [{ code: "PAP", label: "PAP supplies", active: true }],
      },
    ],
  }),
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  ...work,
}));

import { WorkspaceProvider } from "../../../app/WorkspaceContext";
import { ApiError } from "../../../lib/api";
import { ClassicToastProvider, ConfirmProvider } from "../../components";
import { DashboardPage } from "./DashboardPage";
import { ProductListPage } from "./ProductListPage";
import { ProductPage } from "./ProductPage";
import { PurchaseOrderListPage } from "./PurchaseOrderListPage";
import { PurchaseOrderPage } from "./PurchaseOrderPage";
import { PurchaseAddPage } from "./PurchasesPages";
import { SerialNoStatusPage, InventoryStatusPage } from "./StatusPages";
import { TransferPage } from "./TransferPages";
import { VendorPage } from "./VendorPage";

const item = {
  id: "i1",
  code: "CPAP-1",
  name: "CPAP machine",
  billing_code: "E0601",
  manufacturer: "Acme",
  unit: "EA",
  serialized: false,
  lot_tracked: false,
  reorder_point: 2,
  active: true,
  unit_cost: 25000,
  cost_currency: "USD",
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
  source: "person",
};
const place = (id: string, name: string) => ({
  id,
  code: id,
  name,
  kind: "warehouse",
  branch_id: null,
  active: true,
  place: {},
  created_at: "",
  updated_at: "",
});
const vendor = {
  id: "v1",
  name: "Medline",
  code: "MED",
  email: "orders@medline.test",
  phone: "555-0100",
  addresses: [],
  terms_days: 30,
  currency: "USD",
  tax_form_received: false,
  has_remittance_note: false,
  remittance_secret_ref: "",
  active: true,
  created_at: "",
  updated_at: "",
  source: "person",
};
const figures = {
  item,
  on_hand: 7,
  held_for_orders: 2,
  held_for_transfers: 0,
  in_transit: 0,
  available: 5,
  on_order: 3,
  on_rent: 4,
};

function ready() {
  inv.fetchItems.mockResolvedValue({ rows: [item], total: 1 });
  inv.fetchItem.mockResolvedValue(item);
  inv.fetchLocations.mockResolvedValue([place("l1", "Main Warehouse"), place("l2", "Van 2")]);
  inv.fetchFigures.mockResolvedValue({ rows: [figures], total: 1 });
  inv.fetchMovements.mockResolvedValue({ rows: [], total: 4 });
  inv.fetchSerials.mockResolvedValue({
    rows: [
      {
        id: "s1",
        item_id: "i1",
        serial: "SN-001",
        status: "in_stock",
        location_id: "l1",
        order_id: null,
        order_item_id: null,
        transfer_id: null,
        created_at: "",
        updated_at: "",
      },
    ],
    total: 9,
  });
  inv.fetchTransfers.mockResolvedValue({ rows: [], total: 1 });
  pay.fetchVendors.mockResolvedValue({ rows: [vendor], total: 3 });
  pay.fetchVendorItems.mockResolvedValue([
    {
      id: "vi1",
      vendor_id: "v1",
      item_id: "i1",
      vendor_part_number: "M-1",
      unit_cost: 24000,
      currency: "USD",
      minimum_order: 1,
      preferred: true,
      active: true,
      notes: "",
      created_at: "",
      updated_at: "",
    },
  ]);
  pay.fetchPos.mockResolvedValue({
    rows: [
      {
        id: "po1",
        number: "PO-1001",
        vendor_id: "v1",
        status: "draft",
        lines: [],
        created_at: "2026-11-20T10:00:00Z",
        source: "person",
        total: 0,
        currency: "USD",
        tracking: [],
      },
    ],
    total: 2,
  });
  work.fetchPeople.mockResolvedValue({ members: [], invitations: [] });
  work.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  work.fetchBranches.mockResolvedValue([]);
  inv.fetchTopItems.mockResolvedValue([{ item_id: "i1", code: "CPAP-1", name: "CPAP machine", units: 6, movements: 2 }]);
  inv.fetchParLevels.mockResolvedValue([]);
  inv.saveAssetNumbers.mockResolvedValue([]);
  pay.fetchPurchases.mockResolvedValue({ rows: [], total: 4 });
  buy.saveVendorDetails.mockImplementation((_t: string, _v: string, details: unknown) => Promise.resolve(details));
  buy.fetchManyPoDetails.mockResolvedValue(new Map());
  buy.fetchManyVendorDetails.mockResolvedValue(new Map());
  buy.fetchPoDetailHistory.mockResolvedValue([]);
  buy.fetchPoDetails.mockResolvedValue({});
  buy.savePoDetails.mockImplementation((_t: string, _p: string, details: unknown) => Promise.resolve(details));
  sched.fetchResources.mockResolvedValue({ rows: [{ id: "r1", name: "Van driver", kind: "driver", active: true }], total: 1 });
}

function show(element: ReactNode, at: string, path: string) {
  const router = createMemoryRouter(
    [
      { path, element },
      { path: "*", element: <p>Elsewhere</p> },
    ],
    { initialEntries: [at] },
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ClassicToastProvider>
        <ConfirmProvider>
          <WorkspaceProvider fallback={<p>No organization</p>}>
            <div className="ca-classic">
              <RouterProvider router={router} />
            </div>
          </WorkspaceProvider>
        </ConfirmProvider>
      </ClassicToastProvider>
    </QueryClientProvider>,
  );
  return router;
}

const BASE = "/classic/inventory/inventoryDashboard";

vi.setConfig({ testTimeout: 30_000 });

afterEach(() => {
  vi.clearAllMocks();
});

describe("classic inventory", () => {
  it("shows the dashboard buckets, the charts and the recent products", async () => {
    ready();
    show(<DashboardPage />, BASE, BASE);
    expect(await screen.findByLabelText("Vendor: 3", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(await screen.findByLabelText("Product: 1")).toBeTruthy();
    expect(await screen.findByLabelText("Purchase Order: 2")).toBeTruthy();
    expect(await screen.findByLabelText("Purchase: 4")).toBeTruthy();
    expect(await screen.findByLabelText("Transfer Inventory: 2")).toBeTruthy();
    expect(await screen.findByLabelText("Serial No. Status: 9")).toBeTruthy();
    expect(within(await screen.findByRole("region", { name: "Inventory Status" })).getAllByText("On - Rent: 4").length).toBeGreaterThan(0);
    const recent = await screen.findByRole("table", {
      name: "Recent products",
    });
    expect(within(recent).getByText("CPAP-1")).toBeTruthy();
    expect(within(recent).getByText("Medline")).toBeTruthy();
  });

  it("lists products and opens one", async () => {
    ready();
    const router = show(<ProductListPage />, `${BASE}/product`, `${BASE}/product`);
    const grid = await screen.findByRole("table", { name: "Products" });
    fireEvent.click(await within(grid).findByText("CPAP machine"));
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/product/i1`));
  });

  it("adds a product through the API", async () => {
    ready();
    inv.addItem.mockResolvedValue({ ...item, id: "i2", code: "MASK-9" });
    const router = show(<ProductPage />, `${BASE}/product/productAdd`, `${BASE}/product/productAdd`);
    fireEvent.change(await screen.findByLabelText(/^Product ID/), {
      target: { value: "MASK-9" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /^Product Description/ }), {
      target: { value: "Full face mask" },
    });
    fireEvent.change(screen.getByLabelText("HCPCS"), {
      target: { value: "A7030" },
    });
    fireEvent.change(screen.getByLabelText("Cost"), {
      target: { value: "42.50" },
    });
    await waitFor(() => expect(screen.getAllByRole("option", { name: "PAP supplies" }).length).toBe(1));
    fireEvent.change(screen.getByLabelText("Product Group"), { target: { value: "PAP" } });
    fireEvent.change(screen.getByLabelText("Reference ID"), { target: { value: "REF-7" } });
    fireEvent.change(screen.getByLabelText("Retail Price"), { target: { value: "60" } });
    fireEvent.change(screen.getByLabelText("Reorder Quantity"), { target: { value: "12" } });
    fireEvent.change(screen.getByLabelText("Link"), { target: { value: "https://video.example.test/mask" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(inv.addItem).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({
          code: "MASK-9",
          name: "Full face mask",
          billing_code: "A7030",
          unit_cost: 4250,
          cost_currency: "USD",
          details: expect.objectContaining({
            product_group: "PAP",
            reference_id: "REF-7",
            retail_price: 6000,
            reorder_quantity: 12,
            video_url: "https://video.example.test/mask",
          }),
        }),
      ),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/product/i2`));
  });

  it("asks for the required product fields", async () => {
    ready();
    show(<ProductPage />, `${BASE}/product/productAdd`, `${BASE}/product/productAdd`);
    fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(await screen.findByText("Product ID is Required")).toBeTruthy();
    expect(inv.addItem).not.toHaveBeenCalled();
  });

  it("adds a vendor through the API", async () => {
    ready();
    pay.addVendor.mockResolvedValue({ ...vendor, id: "v9" });
    show(<VendorPage />, `${BASE}/vendor/vendorAdd`, `${BASE}/vendor/vendorAdd`);
    fireEvent.change(await screen.findByLabelText(/^Vendor/), {
      target: { value: "Resmed" },
    });
    fireEvent.change(screen.getByLabelText("Phone"), {
      target: { value: "555-0199" },
    });
    fireEvent.change(screen.getByLabelText("Terms"), {
      target: { value: "45" },
    });
    fireEvent.change(screen.getByLabelText("Website"), { target: { value: "resmed.example.test" } });
    fireEvent.change(screen.getByLabelText("Contact Name"), { target: { value: "Jordan Lee" } });
    fireEvent.change(screen.getByLabelText("Fax"), { target: { value: "555-0198" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(pay.addVendor).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({
          name: "Resmed",
          phone: "555-0199",
          terms_days: 45,
          active: true,
        }),
      ),
    );
    await waitFor(() =>
      expect(buy.saveVendorDetails).toHaveBeenCalledWith("t1", "v9", {
        company_type: "",
        website: "resmed.example.test",
        contact_name: "Jordan Lee",
        fax: "555-0198",
      }),
    );
  });

  it("filters the top products by the start and end dates", async () => {
    ready();
    show(<DashboardPage />, BASE, BASE);
    await waitFor(() => expect(inv.fetchTopItems).toHaveBeenCalledWith("t1", "delivered", expect.any(String), expect.any(String)));
    fireEvent.change(screen.getByLabelText(/^Start Date/), { target: { value: "2026-11-01" } });
    fireEvent.change(screen.getByLabelText(/^End Date/), { target: { value: "2026-11-30" } });
    await waitFor(() => expect(inv.fetchTopItems).toHaveBeenCalledWith("t1", "delivered", "2026-11-01", "2026-11-30"));
    expect(await screen.findByTitle("CPAP-1 - CPAP machine: Quantity 6")).toBeTruthy();
  });

  it("keeps a purchase open on Save", async () => {
    ready();
    pay.addPurchase.mockResolvedValue({ id: "pu1" });
    const router = show(<PurchaseAddPage />, `${BASE}/purchases/addPurchase`, `${BASE}/purchases/addPurchase`);
    const table = await screen.findByRole("table", { name: "Product Details" });
    await waitFor(() => expect(within(table).getAllByRole("option", { name: "CPAP-1 - CPAP machine" }).length).toBe(1));
    fireEvent.change(within(table).getByLabelText("Qty"), { target: { value: "3" } });
    fireEvent.change(within(table).getByLabelText("Product"), { target: { value: "i1" } });
    fireEvent.change(within(table).getByLabelText("Warehouse"), { target: { value: "l1" } });
    expect((within(table).getByLabelText("Cost") as HTMLInputElement).value).toBe("240.00");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(pay.addPurchase).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({
          vendor_id: "v1",
          location_id: "l1",
          lines: [expect.objectContaining({ item_id: "i1", quantity: 3, unit_cost: 24000 })],
        }),
        false,
      ),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe(`${BASE}/purchases/addPurchase/pu1`));
  });

  it("saves a purchase order's shipping details and cancelled quantity", async () => {
    ready();
    const po = {
      id: "po1",
      number: "PO-1001",
      vendor_id: "v1",
      status: "sent",
      lines: [{ id: "pl1", item_id: "i1", description: "", quantity: 5, unit_cost: 24000, amount: 120000, received: 2, vendor_part_number: "" }],
      created_at: "2026-11-20T10:00:00Z",
      updated_at: "2026-11-20T10:00:00Z",
      source: "person",
      total: 120000,
      currency: "USD",
      tracking: [],
      notes: "",
      expected_on: null,
      created_by: null,
      sent_reference: "",
    };
    pay.fetchPo.mockResolvedValue(po);
    pay.fetchPoHistory.mockResolvedValue([]);
    show(<PurchaseOrderPage />, `${BASE}/purchase-order/add-purchase-order/po1`, `${BASE}/purchase-order/add-purchase-order/:poId`);
    fireEvent.change(await screen.findByLabelText("Shipping Cost"), { target: { value: "15" } });
    fireEvent.change(screen.getByLabelText("Cancelled CPAP-1"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Cancelled should not be greater than the quantity not yet received.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Cancelled CPAP-1"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(buy.savePoDetails).toHaveBeenCalledWith(
        "t1",
        "po1",
        expect.objectContaining({
          shipping_cost: 1500,
          lines: [{ po_line_id: "pl1", returned: 0, cancelled: 3 }],
        }),
      ),
    );
    expect(pay.savePo).not.toHaveBeenCalled();
  });

  it("lists open purchase orders", async () => {
    ready();
    show(<PurchaseOrderListPage />, `${BASE}/purchase-order`, `${BASE}/purchase-order`);
    const grid = await screen.findByRole("table", {
      name: "Purchase orders, open",
    });
    expect(await within(grid).findByText("PO-1001")).toBeTruthy();
    expect(pay.fetchPos).toHaveBeenCalledWith("t1", expect.objectContaining({ limit: 50 }), ["draft", "approved", "sent", "partly_received"]);
  });

  it("requests a transfer between two warehouses", async () => {
    ready();
    inv.requestTransfer.mockResolvedValue({
      id: "tr1",
      number: "TR-1",
      lines: [],
    });
    show(<TransferPage />, `${BASE}/transferInventory/addTransferInventory`, `${BASE}/transferInventory/addTransferInventory`);
    const table = await screen.findByRole("table", { name: "Product Details" });
    await waitFor(() => expect(within(table).getAllByRole("option", { name: "CPAP-1 - CPAP machine" }).length).toBe(1));
    fireEvent.change(within(table).getByLabelText("Qty"), {
      target: { value: "2" },
    });
    fireEvent.change(within(table).getByLabelText("Product"), {
      target: { value: "i1" },
    });
    fireEvent.change(within(table).getByLabelText("Warehouse From"), {
      target: { value: "l1" },
    });
    fireEvent.change(within(table).getByLabelText("Warehouse To"), {
      target: { value: "l2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(inv.requestTransfer).toHaveBeenCalledWith("t1", {
        from_location_id: "l1",
        to_location_id: "l2",
        note: "",
        kind: "",
        assigned_to: null,
        route_on: null,
        lines: [{ item_id: "i1", quantity: 2 }],
      }),
    );
    expect(inv.shipTransfer).not.toHaveBeenCalled();
  });

  it("saves a transfer and puts it on the assigned route", async () => {
    ready();
    inv.requestTransfer.mockResolvedValue({ id: "tr1", number: "TR-1", lines: [] });
    routes.fetchRoutes.mockResolvedValue([]);
    routes.planRoute.mockResolvedValue({ id: "route1" });
    routes.addTransfers.mockResolvedValue({});
    show(<TransferPage />, `${BASE}/transferInventory/addTransferInventory`, `${BASE}/transferInventory/addTransferInventory`);
    const table = await screen.findByRole("table", { name: "Product Details" });
    await waitFor(() => expect(within(table).getAllByRole("option", { name: "CPAP-1 - CPAP machine" }).length).toBe(1));
    fireEvent.change(within(table).getByLabelText("Product"), { target: { value: "i1" } });
    fireEvent.change(within(table).getByLabelText("Warehouse From"), { target: { value: "l1" } });
    fireEvent.change(within(table).getByLabelText("Warehouse To"), { target: { value: "l2" } });
    await waitFor(() => expect(screen.getAllByRole("option", { name: "Restock" }).length).toBe(1));
    await waitFor(() => expect(screen.getAllByRole("option", { name: "Van driver" }).length).toBe(1));
    fireEvent.change(screen.getByLabelText("Transfer Type"), { target: { value: "RESTOCK" } });
    fireEvent.change(screen.getByLabelText("Assign To"), { target: { value: "r1" } });
    fireEvent.change(screen.getByLabelText("Route Date"), { target: { value: "2099-01-05" } });
    fireEvent.click(screen.getByRole("button", { name: "Save & Route" }));
    await waitFor(() => expect(routes.addTransfers).toHaveBeenCalledWith("t1", "route1", ["tr1"]));
    expect(inv.requestTransfer).toHaveBeenCalledWith("t1", expect.objectContaining({ kind: "RESTOCK", assigned_to: "r1", route_on: "2099-01-05" }));
    expect(routes.planRoute).toHaveBeenCalledWith("t1", "2099-01-05", "r1");
  });

  it("shows inventory status and serial numbers", async () => {
    ready();
    show(<InventoryStatusPage />, `${BASE}/inventoryStatus`, `${BASE}/inventoryStatus`);
    const status = await screen.findByRole("table", {
      name: "Inventory Status",
    });
    expect(await within(status).findByText("CPAP-1 - CPAP machine")).toBeTruthy();
  });

  it("searches serial numbers by warehouse", async () => {
    ready();
    show(<SerialNoStatusPage />, `${BASE}/searchSerialNoStatus`, `${BASE}/searchSerialNoStatus`);
    const grid = await screen.findByRole("table", { name: "Serial numbers" });
    expect(await within(grid).findByText("SN-001")).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("option", { name: "Main Warehouse" }).length).toBeGreaterThan(0));
    fireEvent.change(screen.getByLabelText("Warehouse"), {
      target: { value: "l1" },
    });
    await waitFor(() => expect(inv.fetchSerials).toHaveBeenCalledWith("t1", expect.objectContaining({ location_id: "l1", offset: 0 })));
  });
});
