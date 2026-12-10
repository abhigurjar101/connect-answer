import { Boxes } from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old Inventory dashboard and its pages. Builder: inventory.
 * New API features: inventory (items, locations, stock, serials, movements, transfers,
 * par levels), payables for vendors, their catalogs and purchase orders, documents for
 * the Documents tabs and billing for fee schedule prices.
 */
const BASE = "/classic/inventory/inventoryDashboard";

export default defineClassicModule({
  id: "inventory",
  builder: "inventory",
  nav: [
    {
      id: "inventory",
      title: "Inventory",
      icon: Boxes,
      order: 7,
      to: BASE,
      permission: "inventory.see",
    },
  ],
  pages: [
    {
      path: BASE,
      title: "Inventory Dashboard",
      newPath: "/app/inventory",
      lazy: () => import("./DashboardPage").then((m) => m.DashboardPage),
    },
    {
      path: `${BASE}/vendor`,
      title: "Vendor",
      lazy: () => import("./VendorListPage").then((m) => m.VendorListPage),
    },
    {
      path: `${BASE}/vendor/vendorAdd`,
      title: "Add Vendor",
      lazy: () => import("./VendorPage").then((m) => m.VendorPage),
    },
    {
      path: `${BASE}/vendor/vendorAdd/:vendorId`,
      title: "Edit Vendor",
      newPath: "/app/payables/vendors/:vendorId",
      lazy: () => import("./VendorPage").then((m) => m.VendorPage),
    },
    {
      path: `${BASE}/product`,
      title: "Product Management",
      lazy: () => import("./ProductListPage").then((m) => m.ProductListPage),
    },
    {
      path: `${BASE}/product/productAdd`,
      title: "Add Product",
      lazy: () => import("./ProductPage").then((m) => m.ProductPage),
    },
    {
      path: `${BASE}/product/:itemId`,
      title: "Edit Product",
      newPath: "/app/inventory/items/:itemId",
      lazy: () => import("./ProductPage").then((m) => m.ProductPage),
    },
    {
      path: `${BASE}/purchase-order`,
      title: "Purchase Order",
      lazy: () => import("./PurchaseOrderListPage").then((m) => m.PurchaseOrderListPage),
    },
    {
      path: `${BASE}/purchase-order/add-purchase-order`,
      title: "Add Purchase Order",
      lazy: () => import("./PurchaseOrderPage").then((m) => m.PurchaseOrderPage),
    },
    {
      path: `${BASE}/purchase-order/add-purchase-order/:poId`,
      title: "Edit Purchase Order",
      newPath: "/app/payables/purchase-orders/:poId",
      lazy: () => import("./PurchaseOrderPage").then((m) => m.PurchaseOrderPage),
    },
    {
      path: `${BASE}/purchases`,
      title: "Purchases",
      lazy: () => import("./PurchasesPages").then((m) => m.PurchasesListPage),
    },
    {
      path: `${BASE}/purchases/addPurchase`,
      title: "Add Purchase",
      lazy: () => import("./PurchasesPages").then((m) => m.PurchaseAddPage),
    },
    {
      path: `${BASE}/purchases/addPurchase/:purchaseId`,
      title: "Edit Purchase",
      lazy: () => import("./PurchasesPages").then((m) => m.PurchaseAddPage),
    },
    {
      path: `${BASE}/transferInventory`,
      title: "Transfer Inventory",
      lazy: () => import("./TransferPages").then((m) => m.TransferListPage),
    },
    {
      path: `${BASE}/transferInventory/addTransferInventory`,
      title: "Add Transfer Inventory",
      lazy: () => import("./TransferPages").then((m) => m.TransferPage),
    },
    {
      path: `${BASE}/transferInventory/addTransferInventory/:transferId`,
      title: "Transfer Inventory",
      newPath: "/app/inventory/transfers/:transferId",
      lazy: () => import("./TransferPages").then((m) => m.TransferPage),
    },
    {
      path: `${BASE}/inventoryStatus`,
      title: "Inventory Status",
      lazy: () => import("./StatusPages").then((m) => m.InventoryStatusPage),
    },
    {
      path: `${BASE}/searchSerialNoStatus`,
      title: "Serial Numbers",
      lazy: () => import("./StatusPages").then((m) => m.SerialNoStatusPage),
    },
  ],
});
