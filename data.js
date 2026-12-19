(function (global) {
  "use strict";

  function escapeXml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  function svgDataUrl(svg) {
    return "data:image/svg+xml;charset=UTF-8," + encodeURIComponent(svg.trim());
  }

  function makeParkingIllustration(opts) {
    const bgTop = opts.bgTop || "#0f766e";
    const bgBottom = opts.bgBottom || "#1e293b";
    const accent = opts.accent || "#14b8a6";
    const carColor = opts.carColor || "#f8fafc";
    const label = opts.label || "Reserved Bay";
    const sublabel = opts.sublabel || "ParkShare Verified";
    const mode = opts.mode || "garage";

    let scene = "";
    if (mode === "ev") {
      scene = `
        <rect x="60" y="95" width="520" height="235" rx="16" fill="#0f172a" fill-opacity="0.35" stroke="#99f6e4" stroke-opacity="0.35"/>
        <rect x="105" y="135" width="38" height="145" rx="8" fill="#14b8a6"/>
        <path d="M124 162 L114 185 H125 L119 208 L136 179 H125 Z" fill="#fef08a"/>
        <path d="M143 190 C175 190 175 235 205 235" fill="none" stroke="#5eead4" stroke-width="4" stroke-linecap="round"/>
        <rect x="205" y="180" width="245" height="92" rx="22" fill="${carColor}"/>
        <path d="M242 180 L275 135 H390 L422 180 Z" fill="${carColor}" fill-opacity="0.92"/>
        <rect x="278" y="145" width="52" height="28" rx="5" fill="#0f172a" fill-opacity="0.72"/>
        <rect x="338" y="145" width="50" height="28" rx="5" fill="#0f172a" fill-opacity="0.72"/>
        <circle cx="258" cy="274" r="24" fill="#0f172a"/>
        <circle cx="258" cy="274" r="10" fill="#94a3b8"/>
        <circle cx="400" cy="274" r="24" fill="#0f172a"/>
        <circle cx="400" cy="274" r="10" fill="#94a3b8"/>
      `;
    } else if (mode === "driveway") {
      scene = `
        <polygon points="85,165 260,82 435,165 435,288 85,288" fill="#ffffff" fill-opacity="0.14"/>
        <polygon points="65,172 260,72 455,172" fill="none" stroke="#fed7aa" stroke-width="8" stroke-linejoin="round"/>
        <rect x="135" y="192" width="120" height="96" rx="8" fill="#ffffff" fill-opacity="0.22"/>
        <rect x="300" y="210" width="250" height="84" rx="18" fill="${carColor}"/>
        <path d="M335 210 L365 170 H470 L500 210 Z" fill="${carColor}" fill-opacity="0.9"/>
        <circle cx="348" cy="294" r="21" fill="#0f172a"/>
        <circle cx="348" cy="294" r="9" fill="#cbd5e1"/>
        <circle cx="496" cy="294" r="21" fill="#0f172a"/>
        <circle cx="496" cy="294" r="9" fill="#cbd5e1"/>
        <circle cx="525" cy="112" r="28" fill="#fef08a" fill-opacity="0.85"/>
      `;
    } else if (mode === "lot") {
      scene = `
        <rect x="48" y="135" width="544" height="195" rx="14" fill="#0f172a" fill-opacity="0.32"/>
        <line x1="175" y1="150" x2="175" y2="315" stroke="#ffffff" stroke-opacity="0.65" stroke-width="5" stroke-dasharray="10 8"/>
        <line x1="320" y1="150" x2="320" y2="315" stroke="#ffffff" stroke-opacity="0.65" stroke-width="5" stroke-dasharray="10 8"/>
        <line x1="465" y1="150" x2="465" y2="315" stroke="#ffffff" stroke-opacity="0.65" stroke-width="5" stroke-dasharray="10 8"/>
        <rect x="75" y="175" width="76" height="118" rx="14" fill="${accent}"/>
        <text x="113" y="246" text-anchor="middle" font-family="system-ui, sans-serif" font-size="38" font-weight="800" fill="#ffffff">P</text>
        <rect x="208" y="182" width="84" height="112" rx="16" fill="${carColor}"/>
        <rect x="218" y="198" width="64" height="34" rx="6" fill="#334155"/>
        <rect x="352" y="182" width="84" height="112" rx="16" fill="#93c5fd"/>
        <rect x="362" y="198" width="64" height="34" rx="6" fill="#1e293b"/>
      `;
    } else {
      scene = `
        <rect x="70" y="100" width="500" height="225" rx="14" fill="#0f172a" fill-opacity="0.35" stroke="#ffffff" stroke-opacity="0.22"/>
        <line x1="70" y1="142" x2="570" y2="142" stroke="#ffffff" stroke-opacity="0.22" stroke-width="4"/>
        <rect x="108" y="162" width="64" height="64" rx="12" fill="${accent}"/>
        <text x="140" y="208" text-anchor="middle" font-family="system-ui, sans-serif" font-size="38" font-weight="800" fill="#ffffff">P</text>
        <rect x="210" y="182" width="270" height="94" rx="22" fill="${carColor}"/>
        <path d="M250 182 L285 138 H410 L446 182 Z" fill="${carColor}" fill-opacity="0.92"/>
        <rect x="288" y="148" width="54" height="28" rx="5" fill="#1e293b" fill-opacity="0.8"/>
        <rect x="350" y="148" width="54" height="28" rx="5" fill="#1e293b" fill-opacity="0.8"/>
        <circle cx="268" cy="276" r="24" fill="#0f172a"/>
        <circle cx="268" cy="276" r="10" fill="#cbd5e1"/>
        <circle cx="422" cy="276" r="24" fill="#0f172a"/>
        <circle cx="422" cy="276" r="10" fill="#cbd5e1"/>
      `;
    }

    return svgDataUrl(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 400" width="640" height="400">
        <defs>
          <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="${bgTop}"/>
            <stop offset="100%" stop-color="${bgBottom}"/>
          </linearGradient>
        </defs>
        <rect width="640" height="400" fill="url(#g)"/>
        <circle cx="560" cy="64" r="110" fill="#ffffff" fill-opacity="0.06"/>
        <circle cx="90" cy="360" r="140" fill="#ffffff" fill-opacity="0.05"/>
        ${scene}
        <rect x="32" y="28" width="270" height="52" rx="12" fill="#0f172a" fill-opacity="0.55"/>
        <text x="48" y="51" font-family="system-ui, -apple-system, sans-serif" font-size="16" font-weight="700" fill="#ffffff">${escapeXml(label)}</text>
        <text x="48" y="70" font-family="system-ui, -apple-system, sans-serif" font-size="12" font-weight="500" fill="#cbd5e1">${escapeXml(sublabel)}</text>
      </svg>
    `);
  }

  const SAMPLE_PHOTOS = {
    garageMain: makeParkingIllustration({
      mode: "garage",
      bgTop: "#0f766e",
      bgBottom: "#0f172a",
      accent: "#14b8a6",
      carColor: "#f8fafc",
      label: "Covered Garage Bay",
      sublabel: "Keyless gate & security lighting"
    }),
    garageEntry: makeParkingIllustration({
      mode: "lot",
      bgTop: "#115e59",
      bgBottom: "#1e293b",
      accent: "#2dd4bf",
      carColor: "#e2e8f0",
      label: "Wide Clear Bays",
      sublabel: "Easy pull-in access"
    }),
    drivewaySunny: makeParkingIllustration({
      mode: "driveway",
      bgTop: "#0369a1",
      bgBottom: "#1e293b",
      accent: "#38bdf8",
      carColor: "#fef3c7",
      label: "Private Home Driveway",
      sublabel: "2 blocks from transit"
    }),
    drivewayEvening: makeParkingIllustration({
      mode: "driveway",
      bgTop: "#334155",
      bgBottom: "#0f172a",
      accent: "#f59e0b",
      carColor: "#f1f5f9",
      label: "Motion-Lit Driveway",
      sublabel: "Quiet residential street"
    }),
    evCarport: makeParkingIllustration({
      mode: "ev",
      bgTop: "#047857",
      bgBottom: "#064e3b",
      accent: "#34d399",
      carColor: "#ecfeff",
      label: "EV Level-2 Carport",
      sublabel: "Solar canopy + 7.2kW plug"
    }),
    evAngle: makeParkingIllustration({
      mode: "garage",
      bgTop: "#065f46",
      bgBottom: "#0f172a",
      accent: "#10b981",
      carColor: "#d1fae5",
      label: "Dedicated Charger Spot",
      sublabel: "Fits SUVs & sedans"
    }),
    stadiumLot: makeParkingIllustration({
      mode: "lot",
      bgTop: "#1d4ed8",
      bgBottom: "#172554",
      accent: "#3b82f6",
      carColor: "#f8fafc",
      label: "Multi-Spot Paved Lot",
      sublabel: "5 min walk to Arena"
    }),
    airportBay: makeParkingIllustration({
      mode: "lot",
      bgTop: "#4338ca",
      bgBottom: "#1e1b4b",
      accent: "#818cf8",
      carColor: "#e0e7ff",
      label: "Gated Long-Stay Bay",
      sublabel: "24/7 keypad & cameras"
    })
  };

  const PRESET_PHOTO_OPTIONS = [
    { id: "garageMain", label: "Covered Garage", url: SAMPLE_PHOTOS.garageMain },
    { id: "drivewaySunny", label: "Private Driveway", url: SAMPLE_PHOTOS.drivewaySunny },
    { id: "evCarport", label: "EV Charger Bay", url: SAMPLE_PHOTOS.evCarport },
    { id: "stadiumLot", label: "Paved Multi-Spot Lot", url: SAMPLE_PHOTOS.stadiumLot },
    { id: "airportBay", label: "Gated Security Bay", url: SAMPLE_PHOTOS.airportBay }
  ];

  function offsetDate(daysFromToday) {
    const d = new Date();
    d.setDate(d.getDate() + daysFromToday);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}`;
  }

  const INITIAL_DATA = {
    users: [
      {
        id: "owner-maya",
        name: "Maya Lin",
        email: "maya.lin@parkshare.demo",
        role: "owner",
        neighborhood: "Midtown & Arts District",
        joinedAt: "2026-09-12"
      },
      {
        id: "owner-carlos",
        name: "Carlos Rivera",
        email: "carlos.r@parkshare.demo",
        role: "owner",
        neighborhood: "Harborview & Tech Park",
        joinedAt: "2026-10-03"
      },
      {
        id: "driver-alex",
        name: "Alex Kim",
        email: "alex.kim@parkshare.demo",
        role: "driver",
        vehicle: "2024 Hyundai Ioniq 5",
        joinedAt: "2026-10-18"
      },
      {
        id: "driver-priya",
        name: "Priya Nair",
        email: "priya.nair@parkshare.demo",
        role: "driver",
        vehicle: "Honda Civic Hatchback",
        joinedAt: "2026-11-02"
      }
    ],
    currentUserId: "driver-alex",
    listings: [
      {
        id: "space-101",
        ownerId: "owner-maya",
        title: "Covered Midtown Garage — Steps from Metro",
        address: "418 Cedar Ave, Midtown",
        neighborhood: "Midtown",
        hourlyPrice: 85.0,
        availableFrom: "06:00",
        availableTo: "23:00",
        is24Hours: false,
        capacity: 2,
        vehicleSize: "SUV & Sedan",
        features: ["Covered", "CCTV", "Keyless Gate"],
        description:
          "Clean, well-lit residential garage two minutes from Midtown Metro Station. Smooth wide entry suitable for compact cars and mid-size SUVs.",
        instructions: "Enter code #4820 on the keypad by the alley gate. Park in Bay A or B.",
        photos: [SAMPLE_PHOTOS.garageMain, SAMPLE_PHOTOS.garageEntry],
        status: "approved",
        rating: 4.9,
        reviewCount: 28
      },
      {
        id: "space-102",
        ownerId: "owner-maya",
        title: "Solar EV Carport near Arts District",
        address: "92 Gallery Walk, Arts District",
        neighborhood: "Arts District",
        hourlyPrice: 110.0,
        availableFrom: "00:00",
        availableTo: "23:59",
        is24Hours: true,
        capacity: 1,
        vehicleSize: "Any Standard Vehicle",
        features: ["EV Charger", "Covered", "24/7 Access"],
        description:
          "Shaded private carport equipped with a J1772 Level-2 charger (included in hourly rate). Ideal for commuters and weekend gallery visitors.",
        instructions: "Pull all the way under the solar canopy; charger cable hangs on the left post.",
        photos: [SAMPLE_PHOTOS.evCarport, SAMPLE_PHOTOS.evAngle],
        status: "approved",
        rating: 4.95,
        reviewCount: 19
      },
      {
        id: "space-103",
        ownerId: "owner-carlos",
        title: "Quiet Leafy Driveway — Maplewood Station",
        address: "1742 Birchwood Ln, Maplewood",
        neighborhood: "Maplewood",
        hourlyPrice: 50.0,
        availableFrom: "07:00",
        availableTo: "21:00",
        is24Hours: false,
        capacity: 2,
        vehicleSize: "Compact to SUV",
        features: ["Well-Lit", "Easy Pull-In"],
        description:
          "Spacious paved home driveway on a tree-lined street, just a 4-minute walk to Maplewood commuter rail.",
        instructions: "Park on the right side of the driveway to leave the garage door clear.",
        photos: [SAMPLE_PHOTOS.drivewaySunny, SAMPLE_PHOTOS.drivewayEvening],
        status: "approved",
        rating: 4.8,
        reviewCount: 34
      },
      {
        id: "space-104",
        ownerId: "owner-carlos",
        title: "Harborview Paved Lot — Event & Downtown Access",
        address: "305 Pier Blvd, Harborview",
        neighborhood: "Harborview",
        hourlyPrice: 100.0,
        availableFrom: "08:00",
        availableTo: "23:30",
        is24Hours: false,
        capacity: 4,
        vehicleSize: "SUV, Truck & Sedan",
        features: ["CCTV", "Oversized Friendly", "Paved"],
        description:
          "Private commercial courtyard open to ParkShare drivers. Four marked wide spots, five minutes on foot from the waterfront arena and dining.",
        instructions: "Look for the green ParkShare sign at entrance B. Park in spots 1–4.",
        photos: [SAMPLE_PHOTOS.stadiumLot, SAMPLE_PHOTOS.garageEntry],
        status: "approved",
        rating: 4.7,
        reviewCount: 41
      },
      {
        id: "space-105",
        ownerId: "owner-maya",
        title: "Gated Airport Shuttle Bay — 24/7 Keypad",
        address: "880 Skyway Dr, North Terminal",
        neighborhood: "North Terminal",
        hourlyPrice: 70.0,
        availableFrom: "00:00",
        availableTo: "23:59",
        is24Hours: true,
        capacity: 3,
        vehicleSize: "Any Standard Vehicle",
        features: ["24/7 Access", "CCTV", "Keyless Gate"],
        description:
          "Fenced and camera-monitored residential lot 6 minutes from the North Terminal rideshare pickup. Great for day trips or quick pickups.",
        instructions: "Use the 4-digit gate PIN shown in your confirmed booking receipt.",
        photos: [SAMPLE_PHOTOS.airportBay, SAMPLE_PHOTOS.drivewayEvening],
        status: "approved",
        rating: 4.85,
        reviewCount: 22
      },
      {
        id: "space-106",
        ownerId: "owner-carlos",
        title: "Tech Park Courtyard Spot with Level-2 Plug",
        address: "550 Innovation Way, Tech Park",
        neighborhood: "Tech Park",
        hourlyPrice: 95.0,
        availableFrom: "06:30",
        availableTo: "20:00",
        is24Hours: false,
        capacity: 2,
        vehicleSize: "Sedan & Compact SUV",
        features: ["EV Charger", "Keyless Gate", "Well-Lit"],
        description:
          "Weekday & Saturday commuter parking in a secure courtyard right across from the Tech Park campus.",
        instructions: "Scan your booking reference at the intercom or call host on arrival.",
        photos: [SAMPLE_PHOTOS.evAngle, SAMPLE_PHOTOS.evCarport],
        status: "approved",
        rating: 4.9,
        reviewCount: 15
      }
    ],
    bookings: [
      {
        id: "BK-2041",
        spaceId: "space-101",
        driverId: "driver-alex",
        ownerId: "owner-maya",
        date: offsetDate(1),
        startTime: "09:00",
        endTime: "13:00",
        hours: 4,
        hourlyPrice: 85.0,
        grossTotal: 340.0,
        platformFee: 34.0,
        ownerEarnings: 306.0,
        vehicleNote: "2024 Hyundai Ioniq 5",
        paymentMethod: "Demo Wallet (Simulated)",
        status: "approved",
        createdAt: offsetDate(-1)
      },
      {
        id: "BK-2042",
        spaceId: "space-104",
        driverId: "driver-alex",
        ownerId: "owner-carlos",
        date: offsetDate(2),
        startTime: "17:00",
        endTime: "21:00",
        hours: 4,
        hourlyPrice: 100.0,
        grossTotal: 400.0,
        platformFee: 40.0,
        ownerEarnings: 360.0,
        vehicleNote: "2024 Hyundai Ioniq 5",
        paymentMethod: "Pay at Gate (Simulated)",
        status: "pending",
        createdAt: offsetDate(0)
      },
      {
        id: "BK-2038",
        spaceId: "space-102",
        driverId: "driver-priya",
        ownerId: "owner-maya",
        date: offsetDate(1),
        startTime: "10:00",
        endTime: "14:00",
        hours: 4,
        hourlyPrice: 110.0,
        grossTotal: 440.0,
        platformFee: 44.0,
        ownerEarnings: 396.0,
        vehicleNote: "Honda Civic Hatchback",
        paymentMethod: "Demo Wallet (Simulated)",
        status: "pending",
        createdAt: offsetDate(0)
      },
      {
        id: "BK-2031",
        spaceId: "space-105",
        driverId: "driver-alex",
        ownerId: "owner-maya",
        date: offsetDate(-3),
        startTime: "08:00",
        endTime: "14:00",
        hours: 6,
        hourlyPrice: 70.0,
        grossTotal: 420.0,
        platformFee: 42.0,
        ownerEarnings: 378.0,
        vehicleNote: "2024 Hyundai Ioniq 5",
        paymentMethod: "Demo Wallet (Simulated)",
        status: "completed",
        createdAt: offsetDate(-5)
      },
      {
        id: "BK-2029",
        spaceId: "space-103",
        driverId: "driver-priya",
        ownerId: "owner-carlos",
        date: offsetDate(-2),
        startTime: "09:00",
        endTime: "15:00",
        hours: 6,
        hourlyPrice: 50.0,
        grossTotal: 300.0,
        platformFee: 30.0,
        ownerEarnings: 270.0,
        vehicleNote: "Honda Civic Hatchback",
        paymentMethod: "Demo Wallet (Simulated)",
        status: "completed",
        createdAt: offsetDate(-4)
      }
    ]
  };

  global.ParkShareData = {
    SAMPLE_PHOTOS,
    PRESET_PHOTO_OPTIONS,
    INITIAL_DATA,
    offsetDate
  };
})(window);
