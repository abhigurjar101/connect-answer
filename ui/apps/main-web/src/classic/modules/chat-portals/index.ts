import { Building2, MapPin, MessageCircleQuestion, MessagesSquare } from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old chat (header chat panel, "Connect Us"), Patient Dashboard (`chat-dashboard`),
 * Facility Portal (`lab-portal`), Care Navigator (`nurse-navigator`) and Product Tour.
 * Builder: chat-portals. New API features: messaging, contacts, orders, documents,
 * workqueue (notes), scheduling, coverage.
 */
export default defineClassicModule({
  id: "chat-portals",
  builder: "chat-portals",
  nav: [
    {
      id: "chatDashboard",
      title: "Patient Dashboard",
      icon: MessagesSquare,
      order: 3,
      to: "/classic/chatDashboard",
      permission: "messaging.see",
    },
    {
      id: "nurseNavigator",
      title: "Care Navigator",
      icon: MapPin,
      order: 14,
      to: "/classic/nurseNavigator/navigatorDashboard",
    },
    {
      id: "labPortal",
      title: "Facility Portal",
      icon: Building2,
      order: 15,
      to: "/classic/labPortal/labPortalBucketList",
    },
    {
      id: "productTour",
      title: "Product Tour",
      icon: MessageCircleQuestion,
      order: 17,
      to: "/classic/product-tour",
    },
  ],
  pages: [
    {
      path: "/classic/chatDashboard",
      title: "Patient Dashboard",
      newPath: "/app/messaging",
      lazy: () => import("./PatientDashboardPage").then((m) => m.PatientDashboardPage),
    },
    {
      path: "/classic/chatDashboard/broadcastHistory",
      title: "Chat Broadcast History",
      crumbs: [{ label: "Patient Dashboard", to: "/classic/chatDashboard" }],
      lazy: () => import("./BroadcastHistoryPage").then((m) => m.BroadcastHistoryPage),
    },
    {
      path: "/classic/chat",
      title: "Connect Us",
      lazy: () => import("./ConnectUsPage").then((m) => m.ConnectUsPage),
    },
    {
      path: "/classic/nurseNavigator/navigatorDashboard",
      title: "Care Navigator Registration",
      lazy: () => import("./CareNavigatorPage").then((m) => m.CareNavigatorPage),
    },
    {
      path: "/classic/labPortal/labPortalBucketList",
      title: "Facility Portal Dashboard",
      lazy: () => import("./FacilityPortalPages").then((m) => m.FacilityPortalPage),
    },
    {
      path: "/classic/labPortal/labPortalBucketList/:code",
      title: "Facility Portal",
      crumbs: [{ label: "Facility Portal", to: "/classic/labPortal/labPortalBucketList" }],
      lazy: () => import("./FacilityPortalPages").then((m) => m.FacilityBucketPage),
    },
    {
      path: "/classic/labPortal/facilityPortaldownloadList",
      title: "Download Files",
      crumbs: [{ label: "Facility Portal", to: "/classic/labPortal/labPortalBucketList" }],
      lazy: () => import("./FacilityPortalPages").then((m) => m.FacilityDownloadsPage),
    },
    {
      path: "/classic/product-tour",
      title: "Product Tour",
      lazy: () => import("./ProductTourPage").then((m) => m.ProductTourPage),
    },
  ],
});
