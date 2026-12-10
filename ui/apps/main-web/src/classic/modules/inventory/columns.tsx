import { Link } from "react-router";

import { detailsOf, type Figures, type Item, type Serial, type Transfer } from "../../../features/inventory/api";
import { PURCHASE_STATUS, type Purchase, type PurchaseOrder, type Vendor } from "../../../features/payables/api";
import { StatusChip, type GridColumn } from "../../components";
import { dateText, labelOf, money, PO_STATUS_TEXT, productStatus, SERIAL_STATUS_TEXT, shortId, TRANSFER_STATUS_TEXT, type Choice, type Lookups } from "./lib";

/** The old grids' columns, shared by the list pages and the dashboard's "Recent Five". */

export const ACTIVE_OPTIONS = [
  { value: "Active", label: "Active" },
  { value: "Inactive", label: "Inactive" },
];

/** `fax` gives a vendor's fax number (kept with its details); without it the column is empty. */
export function vendorColumns(fax: (vendorId: string) => string = () => ""): GridColumn<Vendor>[] {
  return [
    {
      id: "status",
      header: "Status",
      width: 110,
      value: (row) => (row.active ? "Active" : "Inactive"),
      cell: (row) => <StatusChip status={row.active ? "active" : "inactive"} label={row.active ? "Active" : "Inactive"} />,
      filter: { options: ACTIVE_OPTIONS },
    },
    { id: "name", header: "Vendor" },
    { id: "phone", header: "Phone", width: 140 },
    { id: "email", header: "Email" },
    { id: "fax", header: "Fax", width: 140, hidden: true, value: (row) => fax(row.id) },
  ];
}

/** `lists` gives the labels of the client's product category and group lists. */
export function productColumns(lookups: Lookups, lists: { categories: Choice[]; groups: Choice[] } = { categories: [], groups: [] }): GridColumn<Item>[] {
  return [
    {
      id: "status",
      header: "Status",
      width: 100,
      value: productStatus,
      cell: (row) => <StatusChip status={row.active ? "active" : "inactive"} label={productStatus(row)} />,
      filter: { options: ACTIVE_OPTIONS },
    },
    { id: "code", header: "Product ID", width: 130 },
    { id: "billing_code", header: "HCPCS", width: 100 },
    {
      id: "vendor",
      header: "Vendor",
      value: (row) => lookups.vendorOfItem(row.id)?.name ?? "",
    },
    { id: "name", header: "Product Description" },
    {
      id: "category",
      header: "Product Category",
      hidden: true,
      value: (row) => labelOf(lists.categories, detailsOf(row).product_category),
    },
    {
      id: "group",
      header: "Product Group",
      hidden: true,
      value: (row) => labelOf(lists.groups, detailsOf(row).product_group),
    },
  ];
}

/** `warehouse` names the warehouse an order ships to (kept with its details). */
export function poColumns(lookups: Lookups, warehouse: (po: PurchaseOrder) => string = () => ""): GridColumn<PurchaseOrder>[] {
  return [
    { id: "number", header: "Transaction Id", width: 130 },
    {
      id: "legacy",
      header: "Legacy PO Id",
      value: (row) => (row.source === "legacy" ? row.number : ""),
      width: 120,
    },
    {
      id: "status",
      header: "Status",
      width: 150,
      value: (row) => PO_STATUS_TEXT[row.status] ?? row.status,
      cell: (row) => <StatusChip status={row.status} label={PO_STATUS_TEXT[row.status] ?? row.status} />,
    },
    {
      id: "warehouse",
      header: "Warehouse",
      hidden: true,
      value: warehouse,
    },
    {
      id: "vendor",
      header: "Vendor",
      value: (row) => lookups.vendorName(row.vendor_id),
    },
    {
      id: "created_at",
      header: "Date Created",
      width: 120,
      value: (row) => row.created_at,
      cell: (row) => dateText(row.created_at),
    },
  ];
}

/** A purchase in the old sense: products bought without a purchase order, open until it is
 *  posted (received into the warehouse). Purchases are payables' direct purchases. */
export function purchaseColumns(lookups: Lookups, full: boolean): GridColumn<Purchase>[] {
  const status = (row: Purchase) => (row.status === "received" ? "Posted" : row.status === "draft" ? "Open" : (PURCHASE_STATUS[row.status] ?? row.status));
  const columns: GridColumn<Purchase>[] = [
    { id: "number", header: "Transaction Id", width: 120 },
    {
      id: "purchased_on",
      header: "Transaction Date",
      width: 130,
      cell: (row) => dateText(row.purchased_on),
    },
    { id: "vendor_reference", header: "Reference #" },
    { id: "notes", header: "Comments" },
    {
      id: "status",
      header: "Status",
      width: 90,
      value: status,
      cell: (row) => <StatusChip status={row.status} label={status(row)} tone={row.status === "received" ? "success" : undefined} />,
    },
    {
      id: "by",
      header: "Created By",
      value: (row) => lookups.person(row.created_by),
    },
    {
      id: "created",
      header: "Date Created",
      width: 120,
      value: (row) => row.created_at,
      cell: (row) => dateText(row.created_at),
    },
  ];
  if (!full) return columns;
  return [
    ...columns,
    {
      id: "posted_by",
      header: "Posted By",
      value: (row) => lookups.person(row.received_by),
    },
    {
      id: "posted",
      header: "Date Posted",
      width: 120,
      value: (row) => row.received_at ?? "",
      cell: (row) => dateText(row.received_at),
    },
    {
      id: "product",
      header: "Product",
      value: (row) => row.lines.map((line) => lookups.item(line.item_id)?.code ?? line.description).join(", "),
    },
    { id: "quantity", header: "Order Qty", width: 90, align: "right", value: (row) => row.lines.reduce((sum, line) => sum + line.quantity, 0) },
    {
      id: "serial",
      header: "Serial Number",
      width: 110,
      align: "right",
      value: (row) => row.lines.reduce((sum, line) => sum + line.serials.length, 0),
    },
    { id: "vendor", header: "Vendor", value: (row) => lookups.vendorName(row.vendor_id) },
    { id: "total", header: "Cost($)", width: 100, align: "right", value: (row) => row.total, cell: (row) => money(row.total, row.currency) },
    {
      id: "warehouse",
      header: "Warehouse",
      value: (row) => lookups.location(row.location_id),
    },
  ];
}

export function transferColumns(lookups: Lookups): GridColumn<Transfer>[] {
  return [
    { id: "number", header: "Transaction Id", width: 120 },
    {
      id: "created_at",
      header: "Transaction Date",
      width: 130,
      value: (row) => row.created_at,
      cell: (row) => dateText(row.created_at),
    },
    { id: "tracking", header: "Reference #" },
    { id: "note", header: "Comments" },
    {
      id: "by",
      header: "Created By",
      value: (row) => lookups.person(row.requested_by),
    },
    {
      id: "created",
      header: "Date Created",
      width: 120,
      value: (row) => row.created_at,
      cell: (row) => dateText(row.created_at),
    },
    {
      id: "posted_by",
      header: "Posted By",
      value: (row) => lookups.person(row.received_by),
    },
    {
      id: "received_at",
      header: "Date Posted",
      width: 120,
      value: (row) => row.received_at ?? "",
      cell: (row) => dateText(row.received_at),
    },
    {
      id: "status",
      header: "Status",
      width: 110,
      value: (row) => TRANSFER_STATUS_TEXT[row.status] ?? row.status,
      cell: (row) => <StatusChip status={row.status} label={TRANSFER_STATUS_TEXT[row.status] ?? row.status} />,
      filter: {
        options: Object.values(TRANSFER_STATUS_TEXT).map((text) => ({
          value: text,
          label: text,
        })),
      },
    },
  ];
}

export function serialColumns(lookups: Lookups, withProduct: boolean): GridColumn<Serial>[] {
  const columns: GridColumn<Serial>[] = [
    { id: "serial", header: "Serial No" },
    {
      id: "warehouse",
      header: "Warehouse",
      value: (row) => lookups.location(row.location_id),
    },
    {
      id: "order",
      header: "Order #",
      width: 120,
      value: (row) => (row.order_id ? shortId(row.order_id) : ""),
      cell: (row) => (row.order_id ? <Link to={`/classic/dashboard/user/orders/${row.order_id}`}>{shortId(row.order_id)}</Link> : ""),
    },
    {
      id: "status",
      header: withProduct ? "Work flow" : "Workflow",
      width: 130,
      value: (row) => SERIAL_STATUS_TEXT[row.status] ?? row.status,
      filter: {
        options: Object.values(SERIAL_STATUS_TEXT).map((text) => ({
          value: text,
          label: text,
        })),
      },
    },
  ];
  return withProduct
    ? [
        {
          id: "product",
          header: "Product",
          value: (row) => lookups.itemName(row.item_id),
        },
        ...columns,
      ]
    : columns;
}

export function figureColumns(lookups: Lookups, withStatus: boolean): GridColumn<Figures>[] {
  const columns: GridColumn<Figures>[] = [
    {
      id: "hcpcs",
      header: "HCPCS",
      width: 100,
      value: (row) => row.item.billing_code,
    },
    {
      id: "product",
      header: "Product",
      value: (row) => `${row.item.code} - ${row.item.name}`,
    },
    {
      id: "vendor",
      header: "Vendor",
      value: (row) => lookups.vendorOfItem(row.item.id)?.name ?? "",
    },
    { id: "warehouse", header: "Warehouse", value: () => "All Warehouses" },
    { id: "on_order", header: "QTY Order", align: "right", width: 100 },
    { id: "on_hand", header: "QTY On-Hand", align: "right", width: 110 },
    {
      id: "committed",
      header: "QTY Committed",
      align: "right",
      width: 120,
      value: (row) => row.held_for_orders + row.held_for_transfers,
    },
    { id: "available", header: "QTY Available", align: "right", width: 110 },
    { id: "on_rent", header: "QTY On-Rent", align: "right", width: 110 },
  ];
  if (!withStatus) return columns;
  return [
    {
      id: "status",
      header: "Status",
      width: 100,
      value: (row) => productStatus(row.item),
      filter: { options: ACTIVE_OPTIONS },
    },
    ...columns,
  ];
}
