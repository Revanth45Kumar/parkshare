(function (global) {
  "use strict";

  const store = global.parkShareStore;
  const {
    formatTime12h,
    formatMoney,
    calculateBookingPricing,
    timeToMinutes,
    isLotApproved
  } = global.ParkShareUtils;
  const { PRESET_PHOTO_OPTIONS, offsetDate } = global.ParkShareData;

  const FEATURE_OPTIONS = [
    "Covered",
    "EV Charger",
    "CCTV",
    "Keyless Gate",
    "24/7 Access",
    "Well-Lit",
    "Oversized Friendly",
    "Easy Pull-In"
  ];

  const uiState = {
    view: "browse",
    filters: {
      query: "",
      maxPrice: "",
      date: offsetDate(1),
      startTime: "",
      endTime: "",
      minCapacity: "1",
      features: [],
      sort: "recommended"
    },
    driverTab: "all",
    ownerTab: "all",
    listFormDraft: {
      photos: [PRESET_PHOTO_OPTIONS[1].url]
    },
    modal: null
  };

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safePhotoUrl(url) {
    const fallback = PRESET_PHOTO_OPTIONS[0].url;
    if (typeof url !== "string") return fallback;
    const trimmed = url.trim();
    if (/^data:image\/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i.test(trimmed)) {
      return trimmed;
    }
    if (/^data:image\/svg\+xml;charset=utf-8,/i.test(trimmed)) {
      const lower = decodeURIComponent(trimmed.split(",")[1] || "").toLowerCase();
      if (lower.includes("<svg") && !/(<script|javascript:|<foreignobject|<iframe|<object|<embed|onload=|onerror=|onclick=)/i.test(lower)) {
        return trimmed;
      }
    }
    return fallback;
  }

  function showToast(message, type) {
    const container = document.getElementById("toast-container");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type || "success"}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 3600);
  }

  function buildTimeOptions(selectedValue, includeEmptyLabel) {
    const options = [];
    if (includeEmptyLabel) {
      options.push(`<option value="">${escapeHtml(includeEmptyLabel)}</option>`);
    }
    for (let mins = 0; mins < 24 * 60; mins += 30) {
      const h = String(Math.floor(mins / 60)).padStart(2, "0");
      const m = String(mins % 60).padStart(2, "0");
      const val = `${h}:${m}`;
      const sel = val === selectedValue ? "selected" : "";
      options.push(`<option value="${val}" ${sel}>${escapeHtml(formatTime12h(val))}</option>`);
    }
    options.push(`<option value="23:59" ${selectedValue === "23:59" ? "selected" : ""}>11:59 PM</option>`);
    return options.join("");
  }

  function formatHoursRange(listing) {
    if (listing.is24Hours) return "Open 24/7";
    return `${formatTime12h(listing.availableFrom)} – ${formatTime12h(listing.availableTo)}`;
  }

  function renderStatusBadge(status) {
    const labelMap = {
      pending: "Pending Approval",
      approved: "Approved",
      active: "Approved",
      completed: "Completed",
      declined: "Declined",
      cancelled: "Cancelled",
      paused: "Paused"
    };
    const cls = status === "active" ? "approved" : status;
    return `<span class="status-badge status-${escapeHtml(cls)}">${escapeHtml(labelMap[status] || status)}</span>`;
  }

  function setView(viewName) {
    uiState.view = viewName;
    renderAll();
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (store.isSqliteMode()) {
      store.syncFromSqlite().then(() => {
        if (uiState.view === viewName) renderAll();
      });
    }
  }

  function updateModeBanner() {
    const pill = document.getElementById("mode-pill");
    const desc = document.getElementById("mode-description");
    const resetBtn = document.getElementById("reset-demo-btn");
    const isSqlite = store.isSqliteMode();

    if (pill) {
      pill.textContent = isSqlite ? "Local SQLite DB" : "Local Browser DB";
    }
    if (desc) {
      desc.innerHTML = isSqlite
        ? `Stored locally in <strong>parkshare.db (SQLite)</strong> · <strong>Simulated payments only</strong> — no real card or bank details collected.`
        : `Stored locally in your browser · <strong>Simulated payments only</strong> — no real card or bank details collected.`;
    }
    if (resetBtn) {
      resetBtn.classList.toggle("hidden", isSqlite && !store.demoSeed);
    }
  }

  function updateNavHighlight() {
    document.querySelectorAll("[data-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-view") === uiState.view);
    });

    const user = store.getCurrentUser();
    const driverBadge = document.getElementById("nav-driver-badge");
    const ownerBadge = document.getElementById("nav-owner-badge");

    const driverActiveCount = user
      ? store.getBookingsForDriver(user.id).filter((b) => b.status === "pending" || b.status === "approved").length
      : 0;
    if (driverBadge) {
      driverBadge.textContent = String(driverActiveCount);
      driverBadge.classList.toggle("hidden", driverActiveCount === 0);
    }

    const ownerPendingCount = user
      ? store.getBookingsForOwner(user.id).filter((b) => b.status === "pending").length
      : 0;
    if (ownerBadge) {
      ownerBadge.textContent = String(ownerPendingCount);
      ownerBadge.classList.toggle("hidden", ownerPendingCount === 0);
    }
  }

  function renderHeaderActions() {
    const container = document.getElementById("header-actions");
    if (!container) return;
    const user = store.getCurrentUser();
    if (!user) {
      container.innerHTML = `<button type="button" class="btn btn-primary btn-sm" id="open-auth-btn">Sign Up / Log In</button>`;
      return;
    }

    const initials = user.name
      .split(" ")
      .map((part) => part[0])
      .join("")
      .slice(0, 2)
      .toUpperCase();

    container.innerHTML = `
      <button type="button" class="account-chip" id="open-auth-btn" title="Switch account or sign up">
        <span class="avatar-dot">${escapeHtml(initials)}</span>
        <span class="account-name">${escapeHtml(user.name)}</span>
        <span class="role-pill ${escapeHtml(user.role)}">${escapeHtml(user.role)}</span>
      </button>
    `;
  }

  function getFilteredListings() {
    const all = store.getListings().filter((l) => isLotApproved(l));
    const f = uiState.filters;
    const query = f.query.trim().toLowerCase();
    const maxPrice = f.maxPrice ? Number(f.maxPrice) : null;
    const minCap = f.minCapacity ? Number(f.minCapacity) : 1;

    let result = all.filter((listing) => {
      if (query) {
        const hay = `${listing.title} ${listing.address} ${listing.neighborhood} ${listing.features.join(" ")}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      if (maxPrice !== null && Number(listing.hourlyPrice) > maxPrice) return false;
      if (Number(listing.capacity) < minCap) return false;
      if (f.features.length > 0) {
        const hasAll = f.features.every((feat) => listing.features.includes(feat));
        if (!hasAll) return false;
      }
      if (f.startTime && f.endTime && timeToMinutes(f.endTime) > timeToMinutes(f.startTime)) {
        const avail = store.checkAvailability(listing.id, f.date || offsetDate(1), f.startTime, f.endTime);
        if (!avail.available) return false;
      }
      return true;
    });

    if (f.sort === "price-asc") {
      result = result.slice().sort((a, b) => a.hourlyPrice - b.hourlyPrice);
    } else if (f.sort === "price-desc") {
      result = result.slice().sort((a, b) => b.hourlyPrice - a.hourlyPrice);
    } else if (f.sort === "rating") {
      result = result.slice().sort((a, b) => b.rating - a.rating);
    }

    return result;
  }

  function renderBrowseView() {
    const f = uiState.filters;
    const filtered = getFilteredListings();

    return `
      <div class="container">
        <section class="hero-card" aria-label="Welcome to ParkShare">
          <div class="hero-grid">
            <div>
              <span class="hero-eyebrow">Beginner-Friendly Parking Marketplace</span>
              <h1 class="hero-title">Find reliable neighborhood parking in seconds — or earn from your empty spot.</h1>
              <p class="hero-subtitle">
                Browse approved driveways, garages, and EV spots by price, capacity, and hours. Everything runs locally with simulated payments only.
              </p>
              <div class="hero-actions">
                <button type="button" class="btn btn-soft" id="hero-scroll-search">Browse Approved Spaces</button>
                <button type="button" class="btn btn-secondary" data-view="list-space">List Your Space (90% Payout)</button>
                <button type="button" class="btn btn-secondary" id="hero-signup-btn">Log In / Register</button>
              </div>
            </div>
            <div class="hero-steps">
              <div class="hero-step">
                <span class="step-num">1</span>
                <div><strong>Drivers:</strong> Browse approved spaces, filter by time and capacity, and request a conflict-free booking.</div>
              </div>
              <div class="hero-step">
                <span class="step-num">2</span>
                <div><strong>Owners:</strong> Sign up, publish your space, and manage only your own listings and requests.</div>
              </div>
              <div class="hero-step">
                <span class="step-num">3</span>
                <div><strong>Transparent Earnings:</strong> Owners keep <strong>90%</strong> of every booking after a <strong>10% platform fee</strong>.</div>
              </div>
            </div>
          </div>
        </section>

        <section class="filter-panel" id="search-filters" aria-label="Search and filter parking spaces">
          <div class="filter-grid">
            <div class="field-group">
              <label class="field-label" for="filter-query">Location or Space Name</label>
              <input class="input" id="filter-query" type="search" placeholder="Neighborhood, street, or feature (e.g. Midtown, EV)" value="${escapeHtml(f.query)}" />
            </div>
            <div class="field-group">
              <label class="field-label" for="filter-date">Date</label>
              <input class="input" id="filter-date" type="date" value="${escapeHtml(f.date)}" />
            </div>
            <div class="field-group">
              <label class="field-label" for="filter-start">From Time</label>
              <select class="select" id="filter-start">${buildTimeOptions(f.startTime, "Any start")}</select>
            </div>
            <div class="field-group">
              <label class="field-label" for="filter-end">To Time</label>
              <select class="select" id="filter-end">${buildTimeOptions(f.endTime, "Any end")}</select>
            </div>
            <div class="field-group">
              <label class="field-label" for="filter-price">Max Price / hr</label>
              <select class="select" id="filter-price">
                <option value="" ${f.maxPrice === "" ? "selected" : ""}>Any price</option>
                <option value="60" ${f.maxPrice === "60" ? "selected" : ""}>Up to ₹60/hr</option>
                <option value="90" ${f.maxPrice === "90" ? "selected" : ""}>Up to ₹90/hr</option>
                <option value="120" ${f.maxPrice === "120" ? "selected" : ""}>Up to ₹120/hr</option>
              </select>
            </div>
          </div>

          <div class="filter-chips-row">
            <div class="chip-list" aria-label="Amenity filters">
              ${FEATURE_OPTIONS.slice(0, 5)
                .map(
                  (feat) => `
                    <button type="button" class="filter-chip ${f.features.includes(feat) ? "active" : ""}" data-filter-feature="${escapeHtml(feat)}">
                      ${escapeHtml(feat)}
                    </button>
                  `
                )
                .join("")}
            </div>
            <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
              <select class="select" id="filter-capacity" aria-label="Minimum capacity" style="width:auto; min-height:36px; padding:6px 10px;">
                <option value="1" ${f.minCapacity === "1" ? "selected" : ""}>1+ spot</option>
                <option value="2" ${f.minCapacity === "2" ? "selected" : ""}>2+ spots</option>
                <option value="3" ${f.minCapacity === "3" ? "selected" : ""}>3+ spots</option>
              </select>
              <select class="select" id="filter-sort" aria-label="Sort listings" style="width:auto; min-height:36px; padding:6px 10px;">
                <option value="recommended" ${f.sort === "recommended" ? "selected" : ""}>Sort: Recommended</option>
                <option value="price-asc" ${f.sort === "price-asc" ? "selected" : ""}>Price: Low to High</option>
                <option value="price-desc" ${f.sort === "price-desc" ? "selected" : ""}>Price: High to Low</option>
                <option value="rating" ${f.sort === "rating" ? "selected" : ""}>Top Rated</option>
              </select>
              <button type="button" class="btn btn-secondary btn-sm" id="clear-filters-btn">Clear</button>
            </div>
          </div>
        </section>

        <div class="results-bar">
          <div class="results-count">${filtered.length} approved parking ${filtered.length === 1 ? "space" : "spaces"}</div>
          <span class="muted-text">Click any space to inspect photos &amp; request a booking</span>
        </div>

        ${
          filtered.length === 0
            ? `<div class="empty-state">
                <h3>No matching approved parking spaces found</h3>
                <p>Try clearing some filters, choosing a different time window, or increasing your max hourly price.</p>
                <button type="button" class="btn btn-primary" id="empty-clear-btn">Show All Spaces</button>
              </div>`
            : `<div class="listings-grid">
                ${filtered.map((space) => renderListingCard(space)).join("")}
              </div>`
        }
      </div>
    `;
  }

  function renderListingCard(space) {
    const owner = store.getUserById(space.ownerId);
    const ownerLabel = space.ownerName || (owner && owner.name) || "Local Host";
    const thumb = safePhotoUrl((space.photos && space.photos[0]) || PRESET_PHOTO_OPTIONS[0].url);
    const photoCount = space.photos ? space.photos.length : 1;

    return `
      <article class="listing-card">
        <div class="listing-media">
          <img src="${escapeHtml(thumb)}" alt="${escapeHtml(space.title)}" />
          <span class="price-badge">${escapeHtml(formatMoney(space.hourlyPrice))}/hr</span>
          <span class="photo-count-badge">${photoCount} ${photoCount === 1 ? "photo" : "photos"}</span>
        </div>
        <div class="listing-body">
          <div class="listing-title-row">
            <h2 class="listing-title">${escapeHtml(space.title)}</h2>
            <span class="meta-pill" title="Rating">★ ${Number(space.rating || 5).toFixed(1)}</span>
          </div>
          <p class="listing-address">${escapeHtml(space.address)}</p>
          <div class="listing-meta">
            <span class="meta-pill">${escapeHtml(formatHoursRange(space))}</span>
            <span class="meta-pill">${escapeHtml(space.capacity)} ${Number(space.capacity) === 1 ? "spot" : "spots"}</span>
            ${space.features
              .slice(0, 2)
              .map((feat) => `<span class="meta-pill">${escapeHtml(feat)}</span>`)
              .join("")}
          </div>
          <div class="listing-footer">
            <span class="muted-text">Host: ${escapeHtml(ownerLabel)}</span>
            <button type="button" class="btn btn-primary btn-sm" data-open-space="${escapeHtml(space.id)}">View &amp; Book</button>
          </div>
        </div>
      </article>
    `;
  }

  function renderDriverDashboard() {
    const user = store.getCurrentUser();
    if (!user) {
      return `
        <div class="container">
          <div class="section-card">
            <h1 class="page-title">Driver Dashboard</h1>
            <p class="page-subtitle" style="margin-bottom:16px;">
              Please log in or create an account to view your private bookings and simulated receipts.
            </p>
            <div style="display:flex; flex-wrap:wrap; gap:10px;">
              <button type="button" class="btn btn-primary" id="open-driver-login-btn">Log In</button>
              <button type="button" class="btn btn-secondary" id="open-driver-signup-btn">Register as Driver</button>
            </div>
          </div>
        </div>
      `;
    }

    const allBookings = store.getBookingsForDriver(user.id);
    const tab = uiState.driverTab;

    const filtered = allBookings.filter((b) => {
      if (tab === "all") return true;
      if (tab === "closed") return b.status === "declined" || b.status === "cancelled";
      return b.status === tab;
    });

    const pendingCount = allBookings.filter((b) => b.status === "pending").length;
    const approvedCount = allBookings.filter((b) => b.status === "approved").length;
    const completedSpend = allBookings
      .filter((b) => b.status === "approved" || b.status === "completed")
      .reduce((sum, b) => sum + Number(b.grossTotal), 0);

    return `
      <div class="container">
        <div class="page-header">
          <div>
            <h1 class="page-title">Driver Dashboard</h1>
            <p class="page-subtitle">Track your booking requests, check approval status, and view simulated receipts for ${escapeHtml(user ? user.name : "Guest")}.</p>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button type="button" class="btn btn-primary" data-view="browse">Find a Parking Space</button>
            ${!store.isSqliteMode() && user && user.role === "owner" ? `<button type="button" class="btn btn-secondary" id="switch-sample-driver-btn">Switch to Sample Driver</button>` : ""}
          </div>
        </div>

        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">Total Requests</div>
            <div class="kpi-value">${allBookings.length}</div>
            <div class="kpi-sub">All driver bookings</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Pending Approval</div>
            <div class="kpi-value">${pendingCount}</div>
            <div class="kpi-sub">Awaiting owner response</div>
          </div>
          <div class="kpi-card highlight">
            <div class="kpi-label">Upcoming Approved</div>
            <div class="kpi-value">${approvedCount}</div>
            <div class="kpi-sub">Ready for arrival</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Simulated Spend</div>
            <div class="kpi-value">${escapeHtml(formatMoney(completedSpend))}</div>
            <div class="kpi-sub">Approved &amp; completed only</div>
          </div>
        </div>

        <div class="section-card">
          <div class="section-header">
            <h2 class="section-title">My Bookings</h2>
            <span class="muted-text">Simulated payments only — no card charged</span>
          </div>

          <div class="tabs-row" role="tablist">
            ${[
              ["all", "All"],
              ["pending", "Pending"],
              ["approved", "Approved"],
              ["completed", "Completed"],
              ["closed", "Declined / Cancelled"]
            ]
              .map(
                ([key, label]) =>
                  `<button type="button" class="tab-btn ${tab === key ? "active" : ""}" data-driver-tab="${key}">${label}</button>`
              )
              .join("")}
          </div>

          ${
            filtered.length === 0
              ? `<div class="empty-state">
                  <h3>No bookings in this view yet</h3>
                  <p>Browse approved parking spaces to request a simulated reservation for your preferred date and time.</p>
                  <button type="button" class="btn btn-primary" data-view="browse">Browse Parking Spaces</button>
                </div>`
              : `<div class="stack-list">
                  ${filtered.map((b) => renderDriverBookingCard(b)).join("")}
                </div>`
          }
        </div>
      </div>
    `;
  }

  function renderDriverBookingCard(booking) {
    const space = store.getListingById(booking.spaceId);
    const owner = store.getUserById(booking.ownerId);
    const hostName = (space && space.ownerName) || (owner && owner.name) || "Owner";
    const thumb = safePhotoUrl((space && space.photos && space.photos[0]) || PRESET_PHOTO_OPTIONS[0].url);
    const canCancel = booking.status === "pending" || booking.status === "approved";
    const displayCode = booking.bookingCode || booking.id;

    let statusNote = "";
    if (booking.status === "pending") {
      statusNote = "Waiting for the space owner to approve your time slot.";
    } else if (booking.status === "approved") {
      statusNote = `Confirmed! Arrival instructions: ${space ? space.instructions : "Check space details."}`;
    } else if (booking.status === "completed") {
      statusNote = "Parking session completed (simulated payment settled).";
    } else if (booking.status === "declined") {
      statusNote = "Owner declined this time slot. No simulated funds were deducted.";
    } else if (booking.status === "cancelled") {
      statusNote = "Booking cancelled — slot released and no simulated funds were deducted.";
    }

    return `
      <div class="record-card with-thumb">
        <img class="record-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(space ? space.title : "Parking space")}" />
        <div>
          <div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:4px;">
            <strong>${escapeHtml(space ? space.title : "Parking Space")}</strong>
            ${renderStatusBadge(booking.status)}
            <span class="meta-pill">${escapeHtml(displayCode)}</span>
          </div>
          <div class="muted-text" style="margin-bottom:6px;">
            ${escapeHtml(space ? space.address : "")} · Host: ${escapeHtml(hostName)}
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:8px; font-size:0.86rem; margin-bottom:6px;">
            <span><strong>Date:</strong> ${escapeHtml(booking.date)}</span>
            <span><strong>Time:</strong> ${escapeHtml(formatTime12h(booking.startTime))} – ${escapeHtml(formatTime12h(booking.endTime))} (${booking.hours} hrs)</span>
            <span><strong>Total:</strong> ${escapeHtml(formatMoney(booking.grossTotal))}</span>
          </div>
          <div class="muted-text">${escapeHtml(booking.paymentMethod)} · Vehicle: ${escapeHtml(booking.vehicleNote)}</div>
          <div style="margin-top:6px; font-size:0.84rem; color:var(--text-secondary);">${escapeHtml(statusNote)}</div>
        </div>
        <div class="record-actions">
          ${space ? `<button type="button" class="btn btn-secondary btn-sm" data-open-space="${escapeHtml(space.id)}">View Space</button>` : ""}
          ${canCancel ? `<button type="button" class="btn btn-danger-soft btn-sm" data-booking-action="cancelled" data-booking-id="${escapeHtml(booking.id)}">Cancel</button>` : ""}
        </div>
      </div>
    `;
  }

  function renderOwnerDashboard() {
    const user = store.getCurrentUser();
    const isOwner = user && user.role === "owner";

    if (!isOwner) {
      return `
        <div class="container">
          <div class="section-card">
            <h1 class="page-title">Owner Dashboard</h1>
            <p class="page-subtitle" style="margin-bottom:16px;">
              ${
                user
                  ? `You are currently logged in as <strong>${escapeHtml(user.name)} (${escapeHtml(user.role)})</strong>. Log in with or register a Parking-Space Owner account to manage your own listings, bookings, and estimated earnings.`
                  : `Please log in or register as a Parking-Space Owner to manage your private listings, upcoming bookings, and estimated earnings.`
              }
            </p>
            <div style="display:flex; flex-wrap:wrap; gap:10px;">
              ${!store.isSqliteMode() ? `<button type="button" class="btn btn-primary" id="switch-sample-owner-btn">Explore as Maya Lin (Sample Owner)</button>` : ""}
              <button type="button" class="btn btn-primary" id="open-owner-login-btn">Log In as Owner</button>
              <button type="button" class="btn btn-secondary" id="open-owner-signup-btn">Register as Owner</button>
            </div>
          </div>
        </div>
      `;
    }

    const mySpaces = store.getListings().filter((s) => s.ownerId === user.id);
    const allBookings = store.getBookingsForOwner(user.id);
    const earnings = store.getOwnerEarningsSummary(user.id);
    const todayStr = offsetDate(0);
    const upcomingCount = allBookings.filter(
      (b) => (b.status === "pending" || b.status === "approved") && b.date >= todayStr
    ).length;
    const tab = uiState.ownerTab;

    const filteredBookings = allBookings.filter((b) => {
      if (tab === "all") return true;
      if (tab === "upcoming") return (b.status === "pending" || b.status === "approved") && b.date >= todayStr;
      if (tab === "closed") return b.status === "declined" || b.status === "cancelled";
      return b.status === tab;
    });

    const activeSpacesCount = mySpaces.filter((s) => isLotApproved(s)).length;
    const pendingCount = allBookings.filter((b) => b.status === "pending").length;

    return `
      <div class="container">
        <div class="page-header">
          <div>
            <h1 class="page-title">Owner Dashboard</h1>
            <p class="page-subtitle">Manage your own parking spaces, incoming requests, and estimated payouts after ParkShare's 10% platform fee.</p>
          </div>
          <button type="button" class="btn btn-primary" data-view="list-space">+ List New Space</button>
        </div>

        <div class="kpi-grid">
          <div class="kpi-card highlight">
            <div class="kpi-label">Est. Confirmed Earnings</div>
            <div class="kpi-value">${escapeHtml(formatMoney(earnings.confirmedNet))}</div>
            <div class="kpi-sub">After 10% fee (${escapeHtml(formatMoney(earnings.confirmedGross))} gross)</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Est. Pending Earnings</div>
            <div class="kpi-value">${escapeHtml(formatMoney(earnings.pendingNet))}</div>
            <div class="kpi-sub">From ${pendingCount} pending ${pendingCount === 1 ? "request" : "requests"}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Approved Spaces</div>
            <div class="kpi-value">${activeSpacesCount} / ${mySpaces.length}</div>
            <div class="kpi-sub">Visible to drivers</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Upcoming Bookings</div>
            <div class="kpi-value">${upcomingCount}</div>
            <div class="kpi-sub">${allBookings.length} total across your spaces</div>
          </div>
        </div>

        <div class="section-card">
          <div class="section-header">
            <h2 class="section-title">Estimated Earnings Breakdown (10% Platform Fee)</h2>
            <span class="meta-pill">Simulated Payouts Only</span>
          </div>
          <div class="form-grid-2">
            <div class="earnings-box">
              <strong>Confirmed &amp; Completed Bookings</strong>
              <div class="earnings-line"><span>Gross Booking Revenue</span><span>${escapeHtml(formatMoney(earnings.confirmedGross))}</span></div>
              <div class="earnings-line"><span>ParkShare Platform Fee (10%)</span><span>-${escapeHtml(formatMoney(earnings.confirmedFee))}</span></div>
              <div class="earnings-line total"><span>Estimated Owner Earnings (90%)</span><span>${escapeHtml(formatMoney(earnings.confirmedNet))}</span></div>
            </div>
            <div class="earnings-box">
              <strong>Pending Requests (If Approved)</strong>
              <div class="earnings-line"><span>Gross Request Total</span><span>${escapeHtml(formatMoney(earnings.pendingGross))}</span></div>
              <div class="earnings-line"><span>ParkShare Platform Fee (10%)</span><span>-${escapeHtml(formatMoney(earnings.pendingFee))}</span></div>
              <div class="earnings-line total"><span>Potential Owner Earnings (90%)</span><span>${escapeHtml(formatMoney(earnings.pendingNet))}</span></div>
            </div>
          </div>
        </div>

        <div class="section-card">
          <div class="section-header">
            <h2 class="section-title">Booking Requests &amp; Schedule</h2>
          </div>
          <div class="tabs-row" role="tablist">
            ${[
              ["all", "All"],
              ["upcoming", `Upcoming (${upcomingCount})`],
              ["pending", `Pending (${pendingCount})`],
              ["approved", "Approved"],
              ["completed", "Completed"],
              ["closed", "Declined / Cancelled"]
            ]
              .map(
                ([key, label]) =>
                  `<button type="button" class="tab-btn ${tab === key ? "active" : ""}" data-owner-tab="${key}">${label}</button>`
              )
              .join("")}
          </div>

          ${
            filteredBookings.length === 0
              ? `<div class="empty-state"><h3>No booking requests in this tab</h3><p>When drivers request one of your parking spaces, you can approve or decline them here.</p></div>`
              : `<div class="stack-list">
                  ${filteredBookings.map((b) => renderOwnerBookingCard(b)).join("")}
                </div>`
          }
        </div>

        <div class="section-card">
          <div class="section-header">
            <h2 class="section-title">My Listed Spaces (${mySpaces.length})</h2>
            <button type="button" class="btn btn-soft btn-sm" data-view="list-space">+ Add Space</button>
          </div>
          ${
            mySpaces.length === 0
              ? `<div class="empty-state"><h3>You haven't listed any spaces yet</h3><p>Publish your driveway, garage, or carport in under a minute.</p><button type="button" class="btn btn-primary" data-view="list-space">List Your First Space</button></div>`
              : `<div class="stack-list">
                  ${mySpaces.map((s) => renderOwnerSpaceRow(s)).join("")}
                </div>`
          }
        </div>
      </div>
    `;
  }

  function renderOwnerBookingCard(booking) {
    const space = store.getListingById(booking.spaceId);
    const driver = store.getUserById(booking.driverId);
    const driverLabel = booking.driverName || (driver && driver.name) || "Driver";
    const displayCode = booking.bookingCode || booking.id;

    let statusNote = "";
    if (booking.status === "pending") {
      statusNote = "Status: Pending — awaiting your approval or cancellation.";
    } else if (booking.status === "approved") {
      statusNote = "Status: Approved — spot reserved for driver arrival.";
    } else if (booking.status === "completed") {
      statusNote = "Status: Completed — simulated earnings counted.";
    } else if (booking.status === "declined") {
      statusNote = "Status: Declined — time slot released.";
    } else if (booking.status === "cancelled") {
      statusNote = "Status: Cancelled — slot released back to driver availability.";
    }

    return `
      <div class="record-card booking-row">
        <div>
          <div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:4px;">
            <strong>${escapeHtml(space ? space.title : "Parking Space")}</strong>
            ${renderStatusBadge(booking.status)}
            <span class="meta-pill">${escapeHtml(displayCode)}</span>
          </div>
          <div style="font-size:0.88rem; margin-bottom:6px;">
            <strong>Driver:</strong> ${escapeHtml(driverLabel)} · <strong>Vehicle:</strong> ${escapeHtml(booking.vehicleNote)}
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:10px; font-size:0.86rem; color:var(--text-secondary); margin-bottom:8px;">
            <span><strong>Date:</strong> ${escapeHtml(booking.date)}</span>
            <span><strong>Time:</strong> ${escapeHtml(formatTime12h(booking.startTime))} – ${escapeHtml(formatTime12h(booking.endTime))} (${booking.hours} hrs)</span>
          </div>
          <div style="margin-bottom:8px; font-size:0.84rem; color:var(--text-secondary);">${escapeHtml(statusNote)}</div>
          <div class="earnings-box" style="padding:10px 12px;">
            <div class="earnings-line">
              <span>Gross (${escapeHtml(formatMoney(booking.hourlyPrice))}/hr × ${booking.hours} hrs)</span>
              <span>${escapeHtml(formatMoney(booking.grossTotal))}</span>
            </div>
            <div class="earnings-line">
              <span>Platform Fee (10%)</span>
              <span>-${escapeHtml(formatMoney(booking.platformFee))}</span>
            </div>
            <div class="earnings-line total">
              <span>Your Estimated Earnings</span>
              <span>${escapeHtml(formatMoney(booking.ownerEarnings))}</span>
            </div>
          </div>
        </div>
        <div class="record-actions">
          ${
            booking.status === "pending"
              ? `
                <button type="button" class="btn btn-success btn-sm" data-booking-action="approved" data-booking-id="${escapeHtml(booking.id)}">Approve</button>
                <button type="button" class="btn btn-secondary btn-sm" data-booking-action="declined" data-booking-id="${escapeHtml(booking.id)}">Decline</button>
                <button type="button" class="btn btn-danger-soft btn-sm" data-booking-action="cancelled" data-booking-id="${escapeHtml(booking.id)}">Cancel</button>
              `
              : ""
          }
          ${
            booking.status === "approved"
              ? `
                <button type="button" class="btn btn-primary btn-sm" data-booking-action="completed" data-booking-id="${escapeHtml(booking.id)}">Mark Completed</button>
                <button type="button" class="btn btn-danger-soft btn-sm" data-booking-action="cancelled" data-booking-id="${escapeHtml(booking.id)}">Cancel Booking</button>
              `
              : ""
          }
        </div>
      </div>
    `;
  }

  function renderOwnerSpaceRow(space) {
    const thumb = safePhotoUrl((space.photos && space.photos[0]) || PRESET_PHOTO_OPTIONS[0].url);
    const netPerHour = Number(space.hourlyPrice) * 0.9;
    const approved = isLotApproved(space);

    return `
      <div class="record-card with-thumb">
        <img class="record-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(space.title)}" />
        <div>
          <div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:4px;">
            <strong>${escapeHtml(space.title)}</strong>
            ${renderStatusBadge(space.status)}
          </div>
          <div class="muted-text" style="margin-bottom:6px;">${escapeHtml(space.address)}</div>
          <div style="display:flex; flex-wrap:wrap; gap:8px; font-size:0.85rem;">
            <span class="meta-pill">${escapeHtml(formatMoney(space.hourlyPrice))}/hr (You earn ${escapeHtml(formatMoney(netPerHour))}/hr)</span>
            <span class="meta-pill">${escapeHtml(formatHoursRange(space))}</span>
            <span class="meta-pill">Capacity: ${escapeHtml(space.capacity)} ${Number(space.capacity) === 1 ? "spot" : "spots"}</span>
          </div>
        </div>
        <div class="record-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-edit-space="${escapeHtml(space.id)}">Update Availability</button>
          <button type="button" class="btn btn-soft btn-sm" data-toggle-space="${escapeHtml(space.id)}">
            ${approved ? "Pause Listing" : "Resume Listing"}
          </button>
          <button type="button" class="btn btn-danger-soft btn-sm" data-delete-space="${escapeHtml(space.id)}">Delete</button>
        </div>
      </div>
    `;
  }

  function renderListSpaceView() {
    const user = store.getCurrentUser();
    const isOwner = user && user.role === "owner";

    if (!isOwner) {
      return `
        <div class="container">
          <div class="section-card">
            <h1 class="page-title">List Your Parking Space</h1>
            <p class="page-subtitle" style="margin-bottom:16px;">
              ${
                user
                  ? `You are logged in as a Driver (<strong>${escapeHtml(user.name)}</strong>). Log in with or register a Parking-Space Owner account to publish your driveway, garage, or lot.`
                  : `Log in or register as a Parking-Space Owner to publish your driveway, garage, or lot. No card or bank details required!`
              }
            </p>
            <div style="display:flex; flex-wrap:wrap; gap:10px; margin-bottom:20px;">
              ${!store.isSqliteMode() ? `<button type="button" class="btn btn-primary" id="switch-sample-owner-btn">Switch to Maya Lin (Sample Owner)</button>` : ""}
              <button type="button" class="btn btn-primary" id="open-owner-login-btn">Log In as Owner</button>
              <button type="button" class="btn btn-secondary" id="open-owner-signup-btn">Register as Owner</button>
            </div>
          </div>
        </div>
      `;
    }

    const photos = uiState.listFormDraft.photos || [];
    const defaultPrice = 80;
    const samplePricing = calculateBookingPricing(defaultPrice, "09:00", "13:00");

    return `
      <div class="container">
        <div class="page-header">
          <div>
            <h1 class="page-title">List a Parking Space</h1>
            <p class="page-subtitle">Add your address, hourly rate, available hours, capacity, and photos.</p>
          </div>
          <button type="button" class="btn btn-secondary" data-view="owner-dashboard">Back to Owner Dashboard</button>
        </div>

        <form id="list-space-form" class="form-layout">
          <div class="section-card">
            <div style="display:grid; gap:14px;">
              <div class="field-group">
                <label class="field-label" for="space-title">Space Title *</label>
                <input class="input" id="space-title" name="title" type="text" required placeholder="e.g., Shaded Driveway near Central Station" />
              </div>

              <div class="form-grid-2">
                <div class="field-group">
                  <label class="field-label" for="space-address">Street Address *</label>
                  <input class="input" id="space-address" name="address" type="text" required placeholder="e.g., 214 Oakwood Ave, Midtown" />
                </div>
                <div class="field-group">
                  <label class="field-label" for="space-neighborhood">Neighborhood / Area</label>
                  <input class="input" id="space-neighborhood" name="neighborhood" type="text" placeholder="e.g., Midtown" />
                </div>
              </div>

              <div class="form-grid-2">
                <div class="field-group">
                  <label class="field-label" for="space-price">Hourly Price (₹ INR) *</label>
                  <input class="input" id="space-price" name="hourlyPrice" type="number" min="1" max="5000" step="5" value="80" required />
                  <span class="field-hint">You keep 90% after ParkShare's 10% platform fee.</span>
                </div>
                <div class="field-group">
                  <label class="field-label" for="space-capacity">Capacity (Number of Spots) *</label>
                  <input class="input" id="space-capacity" name="capacity" type="number" min="1" max="50" value="1" required />
                  <span class="field-hint">How many vehicles can park simultaneously.</span>
                </div>
              </div>

              <div class="field-group">
                <label class="checkbox-pill" style="width:fit-content;">
                  <input type="checkbox" id="space-24h" name="is24Hours" />
                  <span>Available 24/7</span>
                </label>
              </div>

              <div class="form-grid-2" id="hours-range-fields">
                <div class="field-group">
                  <label class="field-label" for="space-from">Available From *</label>
                  <select class="select" id="space-from" name="availableFrom">${buildTimeOptions("07:00")}</select>
                </div>
                <div class="field-group">
                  <label class="field-label" for="space-to">Available Until *</label>
                  <select class="select" id="space-to" name="availableTo">${buildTimeOptions("21:00")}</select>
                </div>
              </div>

              <div class="field-group">
                <label class="field-label" for="space-vehicle-size">Vehicle Size Support</label>
                <select class="select" id="space-vehicle-size" name="vehicleSize">
                  <option value="Any Standard Vehicle">Any Standard Vehicle</option>
                  <option value="Compact & Sedan">Compact &amp; Sedan</option>
                  <option value="SUV & Sedan">SUV &amp; Sedan</option>
                  <option value="SUV, Truck & Sedan">SUV, Truck &amp; Sedan (Oversized)</option>
                </select>
              </div>

              <div class="field-group">
                <span class="field-label">Features &amp; Amenities</span>
                <div class="checkbox-grid">
                  ${FEATURE_OPTIONS.map(
                    (feat) => `
                      <label class="checkbox-pill">
                        <input type="checkbox" name="features" value="${escapeHtml(feat)}" />
                        <span>${escapeHtml(feat)}</span>
                      </label>
                    `
                  ).join("")}
                </div>
              </div>

              <div class="field-group">
                <label class="field-label" for="space-description">Description</label>
                <textarea class="textarea" id="space-description" name="description" placeholder="Describe access width, lighting, nearby landmarks..."></textarea>
              </div>

              <div class="field-group">
                <label class="field-label" for="space-instructions">Driver Arrival Instructions</label>
                <input class="input" id="space-instructions" name="instructions" type="text" placeholder="e.g., Pull into left bay; gate code shared upon approval" />
              </div>

              <div class="field-group">
                <label class="field-label" for="space-photo-upload">Photos (Upload PNG/JPG/WebP/GIF or Pick Samples)</label>
                <input class="input" id="space-photo-upload" type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple style="padding:8px;" />
                <span class="field-hint">Max 2 MB per photo (PNG, JPEG, WebP, or GIF; up to 6 photos) or tap a sample photo below.</span>
                <div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:6px;">
                  ${PRESET_PHOTO_OPTIONS.map(
                    (p) => `<button type="button" class="btn btn-secondary btn-sm" data-add-preset-photo="${escapeHtml(p.id)}">+ ${escapeHtml(p.label)}</button>`
                  ).join("")}
                </div>
                <div class="photo-preview-grid" id="list-photo-previews">
                  ${photos
                    .map(
                      (url, idx) => `
                        <div class="photo-thumb-wrap">
                          <img src="${escapeHtml(safePhotoUrl(url))}" alt="Selected space photo ${idx + 1}" />
                          <button type="button" class="photo-remove-btn" data-remove-draft-photo="${idx}" title="Remove photo">×</button>
                        </div>
                      `
                    )
                    .join("")}
                </div>
              </div>

              <div id="list-form-error" class="text-error hidden"></div>
              <button type="submit" class="btn btn-primary btn-block" id="publish-space-btn">Publish Parking Space</button>
            </div>
          </div>

          <aside class="section-card">
            <h2 class="section-title" style="margin-bottom:10px;">Live Earnings Estimator</h2>
            <p class="muted-text" style="margin-top:0;">
              See what you earn after ParkShare's <strong>10% platform fee</strong> (no real payout account needed).
            </p>
            <div class="earnings-box" id="list-earnings-preview">
              <div class="earnings-line"><span>Hourly Rate</span><span>${escapeHtml(formatMoney(defaultPrice))}/hr</span></div>
              <div class="earnings-line"><span>10% Platform Fee</span><span>-${escapeHtml(formatMoney(defaultPrice * 0.1))}/hr</span></div>
              <div class="earnings-line total"><span>Your Net Hourly Rate</span><span>${escapeHtml(formatMoney(defaultPrice * 0.9))}/hr</span></div>
              <div class="earnings-line" style="margin-top:6px;"><span>Example 4-hr booking gross</span><span>${escapeHtml(formatMoney(samplePricing.grossTotal))}</span></div>
              <div class="earnings-line total"><span>Est. 4-hr Owner Earnings</span><span>${escapeHtml(formatMoney(samplePricing.ownerEarnings))}</span></div>
            </div>
          </aside>
        </form>
      </div>
    `;
  }

  async function openSpaceModal(spaceId) {
    if (store.isSqliteMode()) {
      await store.syncFromSqlite();
    }
    const space = store.getListingById(spaceId);
    if (!space) return;
    uiState.modal = {
      type: "space-detail",
      spaceId: space.id,
      photoIndex: 0,
      date: uiState.filters.date || offsetDate(1),
      startTime: uiState.filters.startTime || (space.is24Hours ? "09:00" : space.availableFrom),
      endTime: uiState.filters.endTime || (space.is24Hours ? "13:00" : addHoursFallback(space.availableFrom, 3, space.availableTo)),
      paymentMethod: "Demo Wallet (Simulated)"
    };
    renderModal();
  }

  function addHoursFallback(startStr, hoursToAdd, maxEndStr) {
    const s = timeToMinutes(startStr);
    const maxE = timeToMinutes(maxEndStr);
    if (s === null) return "12:00";
    let target = s + hoursToAdd * 60;
    if (maxE !== null && target > maxE) {
      target = maxE;
    }
    if (target <= s) {
      target = Math.min(23 * 60 + 30, s + 60);
    }
    const h = String(Math.floor(target / 60)).padStart(2, "0");
    const m = String(target % 60).padStart(2, "0");
    return `${h}:${m}`;
  }

  function openAuthModal(preferredRole, authTab) {
    uiState.modal = {
      type: "auth",
      preferredRole: preferredRole || "driver",
      authTab: authTab || "login"
    };
    renderModal();
  }

  function openEditSpaceModal(spaceId) {
    const space = store.getListingById(spaceId);
    if (!space) return;
    uiState.modal = {
      type: "edit-space",
      spaceId: space.id
    };
    renderModal();
  }

  function closeModal() {
    uiState.modal = null;
    renderModal();
  }

  function renderModal() {
    const root = document.getElementById("modal-root");
    const dialog = document.getElementById("modal-dialog");
    if (!root || !dialog) return;

    if (!uiState.modal) {
      root.classList.add("hidden");
      dialog.innerHTML = "";
      return;
    }

    root.classList.remove("hidden");

    if (uiState.modal.type === "space-detail") {
      dialog.innerHTML = buildSpaceDetailModalHtml(uiState.modal);
      attachSpaceDetailHandlers();
    } else if (uiState.modal.type === "auth") {
      dialog.innerHTML = buildAuthModalHtml(uiState.modal);
      addPasswordToggles(dialog);
      attachAuthModalHandlers();
    } else if (uiState.modal.type === "edit-space") {
      dialog.innerHTML = buildEditSpaceModalHtml(uiState.modal.spaceId);
      attachEditSpaceHandlers();
    }
  }

  function buildSpaceDetailModalHtml(modalState) {
    const space = store.getListingById(modalState.spaceId);
    if (!space) return "";
    const owner = store.getUserById(space.ownerId);
    const hostName = space.ownerName || (owner && owner.name) || "Local Host";
    const user = store.getCurrentUser();
    const photos = space.photos && space.photos.length ? space.photos : [PRESET_PHOTO_OPTIONS[0].url];
    const activePhoto = safePhotoUrl(photos[modalState.photoIndex] || photos[0]);
    const availability = store.checkAvailability(space.id, modalState.date, modalState.startTime, modalState.endTime);
    const sameDayReservations = store.getOccupiedWindowsForSpaceDate(space.id, modalState.date);

    return `
      <div class="modal-header">
        <h2 class="modal-title" id="modal-title">${escapeHtml(space.title)}</h2>
        <button type="button" class="modal-close" id="close-modal-btn" aria-label="Close modal">×</button>
      </div>
      <div class="modal-body">
        <div class="gallery-main">
          <img src="${escapeHtml(activePhoto)}" alt="${escapeHtml(space.title)}" />
          <span class="price-badge">${escapeHtml(formatMoney(space.hourlyPrice))}/hr</span>
        </div>
        ${
          photos.length > 1
            ? `<div class="gallery-thumbs">
                ${photos
                  .map(
                    (url, i) => `
                      <button type="button" class="gallery-thumb-btn ${i === modalState.photoIndex ? "active" : ""}" data-gallery-idx="${i}">
                        <img src="${escapeHtml(safePhotoUrl(url))}" alt="Photo ${i + 1}" />
                      </button>
                    `
                  )
                  .join("")}
              </div>`
            : ""
        }

        <div class="detail-grid">
          <div>
            <p style="margin:0 0 6px; font-weight:600;">${escapeHtml(space.address)}</p>
            <div class="listing-meta" style="margin-bottom:12px;">
              <span class="meta-pill">★ ${Number(space.rating || 5).toFixed(1)} (${space.reviewCount} reviews)</span>
              <span class="meta-pill">${escapeHtml(formatHoursRange(space))}</span>
              <span class="meta-pill">Capacity: ${escapeHtml(space.capacity)} ${Number(space.capacity) === 1 ? "spot" : "spots"}</span>
              <span class="meta-pill">${escapeHtml(space.vehicleSize)}</span>
            </div>
            <p style="margin:0 0 12px; color:var(--text-secondary); font-size:0.93rem;">${escapeHtml(space.description)}</p>
            <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:14px;">
              ${space.features.map((feat) => `<span class="meta-pill">${escapeHtml(feat)}</span>`).join("")}
            </div>
            <div class="earnings-box">
              <strong>Hosted by ${escapeHtml(hostName)}</strong>
              <span class="muted-text">${space.addressExact === false ? "Exact street address &amp; arrival instructions are shared once your booking is approved." : "Arrival instructions are shared immediately after your request is approved."}</span>
            </div>
          </div>

          <form id="booking-request-form" class="section-card" style="margin:0;">
            <h3 style="margin:0 0 12px; font-size:1.05rem;">Request a Booking</h3>
            <div style="display:grid; gap:10px;">
              <div class="field-group">
                <label class="field-label" for="book-date">Date</label>
                <input class="input" id="book-date" type="date" value="${escapeHtml(modalState.date)}" required />
              </div>
              <div class="form-grid-2">
                <div class="field-group">
                  <label class="field-label" for="book-start">Start Time</label>
                  <select class="select" id="book-start">${buildTimeOptions(modalState.startTime)}</select>
                </div>
                <div class="field-group">
                  <label class="field-label" for="book-end">End Time</label>
                  <select class="select" id="book-end">${buildTimeOptions(modalState.endTime)}</select>
                </div>
              </div>

              <div class="field-group">
                <label class="field-label" for="book-vehicle">Vehicle Make / Model (Optional)</label>
                <input class="input" id="book-vehicle" type="text" value="${escapeHtml((user && user.vehicle) || "")}" placeholder="e.g., Blue Toyota Camry" />
              </div>

              <div class="field-group">
                <label class="field-label" for="book-pay-method">Simulated Payment Method</label>
                <select class="select" id="book-pay-method">
                  <option value="Demo Wallet (Simulated)" ${modalState.paymentMethod === "Demo Wallet (Simulated)" ? "selected" : ""}>Demo Wallet (₹2,500.00 Simulated)</option>
                  <option value="Pay at Gate (Simulated)" ${modalState.paymentMethod === "Pay at Gate (Simulated)" ? "selected" : ""}>Pay at Gate (Simulated)</option>
                </select>
              </div>

              <div class="sim-pay-notice">
                <strong>Simulated Checkout:</strong> No real credit card, debit card, or bank details are collected or charged.
              </div>

              ${
                sameDayReservations.length > 0
                  ? `<div class="muted-text" style="font-size:0.8rem;">
                      <strong>Reserved on ${escapeHtml(modalState.date)}:</strong>
                      ${sameDayReservations
                        .map((b) => `${escapeHtml(formatTime12h(b.startTime))}–${escapeHtml(formatTime12h(b.endTime))} (${escapeHtml(b.status)})`)
                        .join(", ")}
                    </div>`
                  : ""
              }

              <div id="booking-pricing-summary">
                ${
                  availability.available
                    ? `<div class="earnings-box">
                        <div class="earnings-line">
                          <span>Spots left for this window</span>
                          <span><strong>${availability.remainingSpots}</strong> of ${space.capacity}</span>
                        </div>
                        <div class="earnings-line">
                          <span>${escapeHtml(formatMoney(space.hourlyPrice))}/hr × ${availability.pricing.hours} hrs</span>
                          <span>${escapeHtml(formatMoney(availability.pricing.grossTotal))}</span>
                        </div>
                        <div class="earnings-line total">
                          <span>Estimated Total (Simulated)</span>
                          <span>${escapeHtml(formatMoney(availability.pricing.grossTotal))}</span>
                        </div>
                      </div>`
                    : `<div class="text-error">${escapeHtml(availability.reason)}</div>`
                }
              </div>

              ${
                !user
                  ? `<button type="button" class="btn btn-primary btn-block" id="booking-need-auth-btn">Log In or Register to Request Booking</button>`
                  : `<button type="submit" class="btn btn-primary btn-block" id="submit-booking-btn" ${availability.available ? "" : "disabled"}>
                      Send Booking Request
                    </button>`
              }
            </div>
          </form>
        </div>
      </div>
    `;
  }

  const EYE_ICON_SVG = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/></svg>`;
  const EYE_OFF_ICON_SVG = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/><path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/><path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/></svg>`;

  function addPasswordToggles(rootElement) {
    if (!rootElement) return;
    const inputs = rootElement.querySelectorAll('input[type="password"]');
    inputs.forEach((input) => {
      if (input.dataset.pwToggleAttached === "true") return;
      input.dataset.pwToggleAttached = "true";

      const wrapper = document.createElement("div");
      wrapper.className = "pw-wrap";
      input.parentNode.insertBefore(wrapper, input);
      wrapper.appendChild(input);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pw-toggle";
      btn.innerHTML = EYE_ICON_SVG;
      btn.setAttribute("aria-label", "Show password");
      btn.setAttribute("aria-pressed", "false");

      btn.addEventListener("click", () => {
        const isHidden = input.type === "password";
        input.type = isHidden ? "text" : "password";
        btn.innerHTML = isHidden ? EYE_OFF_ICON_SVG : EYE_ICON_SVG;
        btn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
        btn.setAttribute("aria-pressed", isHidden ? "true" : "false");
      });

      wrapper.appendChild(btn);
    });
  }

  function buildAuthModalHtml(modalState) {
    const current = store.getCurrentUser();
    const isSqlite = store.isSqliteMode();
    const preferredRole = (modalState && modalState.preferredRole) || "driver";
    const authTab = (modalState && modalState.authTab) || "login";

    if (current) {
      return `
        <div class="modal-header">
          <h2 class="modal-title" id="modal-title">My Account</h2>
          <button type="button" class="modal-close" id="close-modal-btn" aria-label="Close modal">×</button>
        </div>
        <div class="modal-body">
          <div class="section-card" style="margin-bottom:16px;">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
              <div>
                <div style="font-weight:700; font-size:1.05rem;">${escapeHtml(current.name)}</div>
                <div class="muted-text">${escapeHtml(current.email)}</div>
                <div style="margin-top:6px;">
                  <span class="role-pill ${escapeHtml(current.role)}">${escapeHtml(current.role)}</span>
                </div>
              </div>
              <button type="button" class="btn btn-danger-soft" id="logout-btn">Log Out</button>
            </div>
          </div>

          ${
            isSqlite
              ? `<form id="change-password-form" class="section-card" style="margin:0;">
                  <h3 style="margin:0 0 8px;">Update Password</h3>
                  <p class="muted-text" style="margin-top:0;">Use at least 8 characters with uppercase, lowercase, number, and special character.</p>
                  <div style="display:grid; gap:10px;">
                    <div class="field-group">
                      <label class="field-label" for="cp-current">Current Password *</label>
                      <input class="input" id="cp-current" name="currentPassword" type="password" required autocomplete="current-password" />
                    </div>
                    <div class="field-group">
                      <label class="field-label" for="cp-new">New Strong Password *</label>
                      <input class="input" id="cp-new" name="newPassword" type="password" minlength="8" required autocomplete="new-password" />
                    </div>
                    <div id="cp-error" class="text-error hidden"></div>
                    <button type="submit" class="btn btn-primary">Update Password</button>
                  </div>
                </form>`
              : ""
          }
        </div>
      `;
    }

    return `
      <div class="modal-header">
        <h2 class="modal-title" id="modal-title">Log In or Register</h2>
        <button type="button" class="modal-close" id="close-modal-btn" aria-label="Close modal">×</button>
      </div>
      <div class="modal-body">
        <div class="tabs-row" role="tablist">
          <button type="button" class="tab-btn ${authTab === "login" ? "active" : ""}" data-auth-tab="login">Log In</button>
          <button type="button" class="tab-btn ${authTab === "signup" ? "active" : ""}" data-auth-tab="signup">Create Account</button>
        </div>

        ${
          authTab === "login"
            ? `<div class="auth-grid">
                <form id="login-form" class="section-card" style="margin:0;">
                  <h3 style="margin:0 0 8px;">Log In with Email &amp; Password</h3>
                  <p class="muted-text" style="margin-top:0;">Access your private bookings, listings, and earnings.</p>
                  <div style="display:grid; gap:10px;">
                    <div class="field-group">
                      <label class="field-label" for="login-email">Email Address *</label>
                      <input class="input" id="login-email" name="email" type="email" required autocomplete="email" placeholder="you@example.com" />
                    </div>
                    <div class="field-group">
                      <label class="field-label" for="login-password">Password *</label>
                      <input class="input" id="login-password" name="password" type="password" required autocomplete="current-password" placeholder="Enter your password" />
                    </div>
                    <div id="login-error" class="text-error hidden"></div>
                    <button type="submit" class="btn btn-primary btn-block" id="login-submit-btn">Log In</button>
                  </div>
                </form>

                <div class="section-card" style="margin:0;">
                  ${
                    isSqlite
                      ? `<h3 style="margin:0 0 8px;">New or Returning User?</h3>
                         <p class="muted-text" style="margin-top:0;">
                           Use <strong>Create Account</strong> to register as a Driver or Parking-Space Owner, or log in with your email and password.
                         </p>
                         <p class="muted-text" style="margin-bottom:0; font-size:0.82rem;">
                           Once logged in, you can update your password inside My Account.
                         </p>`
                      : `<h3 style="margin:0 0 8px;">Switch Sample Account (Browser Mode)</h3>
                         <p class="muted-text" style="margin-top:0;">Switch between sample owners and drivers in browser-only mode.</p>
                         <div style="display:grid; gap:8px;">
                           ${store.state.users
                             .map(
                               (u) => `
                                 <div class="demo-user-card">
                                   <div>
                                     <div style="font-weight:700; font-size:0.92rem;">${escapeHtml(u.name)}</div>
                                     <div class="muted-text" style="font-size:0.78rem;">${escapeHtml(u.email)}</div>
                                   </div>
                                   <div style="display:flex; align-items:center; gap:6px;">
                                     <span class="role-pill ${escapeHtml(u.role)}">${escapeHtml(u.role)}</span>
                                     <button type="button" class="btn btn-secondary btn-sm" data-switch-user="${escapeHtml(u.id)}">Use</button>
                                   </div>
                                 </div>
                               `
                             )
                             .join("")}
                         </div>`
                  }
                </div>
              </div>`
            : `<form id="signup-form" class="section-card" style="margin:0;">
                <h3 style="margin:0 0 8px;">Create a Driver or Owner Account</h3>
                <p class="muted-text" style="margin-top:0;">Passwords are securely hashed — never stored in plain text.</p>
                <div style="display:grid; gap:10px;">
                  <div class="field-group">
                    <label class="field-label" for="signup-role">Account Role *</label>
                    <select class="select" id="signup-role" name="role" required>
                      <option value="driver" ${preferredRole === "driver" ? "selected" : ""}>Driver (Browse &amp; Book Spaces)</option>
                      <option value="owner" ${preferredRole === "owner" ? "selected" : ""}>Parking-Space Owner (List &amp; Manage Spaces)</option>
                    </select>
                  </div>
                  <div class="form-grid-2">
                    <div class="field-group">
                      <label class="field-label" for="signup-name">Full Name *</label>
                      <input class="input" id="signup-name" name="name" type="text" required autocomplete="name" placeholder="e.g., Jordan Taylor" />
                    </div>
                    <div class="field-group">
                      <label class="field-label" for="signup-email">Email Address *</label>
                      <input class="input" id="signup-email" name="email" type="email" required autocomplete="email" placeholder="e.g., jordan@example.com" />
                    </div>
                  </div>
                  <div class="field-group">
                    <label class="field-label" for="signup-password">Password (min 8 chars) *</label>
                    <input class="input" id="signup-password" name="password" type="password" minlength="8" maxlength="128" required autocomplete="new-password" placeholder="At least 8 characters" />
                  </div>
                  <div class="field-group">
                    <label class="field-label" for="signup-extra">Neighborhood or Vehicle (Optional)</label>
                    <input class="input" id="signup-extra" name="extra" type="text" placeholder="e.g., Indiranagar or Hyundai i20" />
                  </div>
                  <label class="checkbox-label" for="signup-accept-terms" style="display:flex; gap:8px; align-items:flex-start; font-size:0.9rem; cursor:pointer;">
                    <input id="signup-accept-terms" name="acceptTerms" type="checkbox" required style="margin-top:3px;" />
                    <span>I am 18+ and agree to the <a href="/terms" target="_blank" rel="noopener noreferrer">Terms</a>.</span>
                  </label>
                  <div id="signup-error" class="text-error hidden"></div>
                  <button type="submit" class="btn btn-primary btn-block" id="signup-submit-btn">Create Account</button>
                </div>
              </form>`
        }
      </div>
    `;
  }

  function buildEditSpaceModalHtml(spaceId) {
    const space = store.getListingById(spaceId);
    if (!space) return "";

    return `
      <div class="modal-header">
        <h2 class="modal-title" id="modal-title">Update Space &amp; Availability</h2>
        <button type="button" class="modal-close" id="close-modal-btn" aria-label="Close modal">×</button>
      </div>
      <div class="modal-body">
        <form id="edit-space-form" style="display:grid; gap:12px;">
          <input type="hidden" name="spaceId" value="${escapeHtml(space.id)}" />
          <div class="field-group">
            <label class="field-label" for="edit-title">Space Title</label>
            <input class="input" id="edit-title" name="title" value="${escapeHtml(space.title)}" required />
          </div>
          <div class="field-group">
            <label class="field-label" for="edit-address">Address</label>
            <input class="input" id="edit-address" name="address" value="${escapeHtml(space.address)}" required />
          </div>
          <div class="form-grid-2">
            <div class="field-group">
              <label class="field-label" for="edit-price">Hourly Price (₹)</label>
              <input class="input" id="edit-price" name="hourlyPrice" type="number" min="1" step="5" value="${escapeHtml(space.hourlyPrice)}" required />
            </div>
            <div class="field-group">
              <label class="field-label" for="edit-capacity">Capacity (Spots)</label>
              <input class="input" id="edit-capacity" name="capacity" type="number" min="1" max="50" value="${escapeHtml(space.capacity)}" required />
            </div>
          </div>
          <div class="field-group">
            <label class="field-label" for="edit-status">Listing Availability Status</label>
            <select class="select" id="edit-status" name="status">
              <option value="approved" ${isLotApproved(space) ? "selected" : ""}>Approved (Visible to Drivers)</option>
              <option value="paused" ${space.status === "paused" ? "selected" : ""}>Paused (Hidden from Search)</option>
            </select>
          </div>
          <div class="field-group">
            <label class="checkbox-pill" style="width:fit-content;">
              <input type="checkbox" id="edit-24h" name="is24Hours" ${space.is24Hours ? "checked" : ""} />
              <span>Available 24/7</span>
            </label>
          </div>
          <div class="form-grid-2 ${space.is24Hours ? "hidden" : ""}" id="edit-hours-row">
            <div class="field-group">
              <label class="field-label" for="edit-from">From</label>
              <select class="select" id="edit-from" name="availableFrom">${buildTimeOptions(space.availableFrom)}</select>
            </div>
            <div class="field-group">
              <label class="field-label" for="edit-to">Until</label>
              <select class="select" id="edit-to" name="availableTo">${buildTimeOptions(space.availableTo)}</select>
            </div>
          </div>
          <div class="field-group">
            <label class="field-label" for="edit-instructions">Arrival Instructions</label>
            <input class="input" id="edit-instructions" name="instructions" value="${escapeHtml(space.instructions)}" />
          </div>
          <div style="display:flex; gap:10px; justify-content:flex-end; margin-top:6px;">
            <button type="button" class="btn btn-secondary" id="cancel-edit-btn">Cancel</button>
            <button type="submit" class="btn btn-primary">Save Availability</button>
          </div>
        </form>
      </div>
    `;
  }

  function attachSpaceDetailHandlers() {
    const closeBtn = document.getElementById("close-modal-btn");
    if (closeBtn) closeBtn.addEventListener("click", closeModal);

    document.querySelectorAll("[data-gallery-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        uiState.modal.photoIndex = Number(btn.getAttribute("data-gallery-idx"));
        renderModal();
      });
    });

    const dateInput = document.getElementById("book-date");
    const startSel = document.getElementById("book-start");
    const endSel = document.getElementById("book-end");
    const paySel = document.getElementById("book-pay-method");

    const refreshPricing = () => {
      if (!uiState.modal) return;
      uiState.modal.date = dateInput.value;
      uiState.modal.startTime = startSel.value;
      uiState.modal.endTime = endSel.value;
      uiState.modal.paymentMethod = paySel.value;
      renderModal();
    };

    [dateInput, startSel, endSel, paySel].forEach((el) => {
      if (el) el.addEventListener("change", refreshPricing);
    });

    const needAuthBtn = document.getElementById("booking-need-auth-btn");
    if (needAuthBtn) {
      needAuthBtn.addEventListener("click", () => openAuthModal("driver", "login"));
    }

    const form = document.getElementById("booking-request-form");
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const submitBtn = document.getElementById("submit-booking-btn");
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.textContent = "Submitting...";
        }

        const vehicleNote = document.getElementById("book-vehicle").value;
        const result = await store.createBooking({
          spaceId: uiState.modal.spaceId,
          date: dateInput.value,
          startTime: startSel.value,
          endTime: endSel.value,
          vehicleNote,
          paymentMethod: paySel.value
        });

        if (!result.ok) {
          showToast(result.error, "error");
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = "Send Booking Request";
          }
          return;
        }

        closeModal();
        showToast(`Booking ${result.booking.bookingCode || result.booking.id} requested! View status in your Driver Dashboard.`, "success");
        setView("driver-dashboard");
      });
    }
  }

  function attachAuthModalHandlers() {
    const closeBtn = document.getElementById("close-modal-btn");
    if (closeBtn) closeBtn.addEventListener("click", closeModal);

    document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        uiState.modal.authTab = btn.getAttribute("data-auth-tab");
        renderModal();
      });
    });

    const isSqlite = store.isSqliteMode();

    document.querySelectorAll("[data-switch-user]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (isSqlite) return;
        const switched = await store.switchUser(btn.getAttribute("data-switch-user"));
        closeModal();
        if (switched) {
          showToast(`Switched to ${switched.name} (${switched.role}).`, "success");
          setView(switched.role === "owner" ? "owner-dashboard" : "browse");
        }
      });
    });

    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        await store.logout();
        closeModal();
        showToast("You have logged out.", "success");
        setView("browse");
      });
    }

    const cpForm = document.getElementById("change-password-form");
    if (cpForm) {
      cpForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(cpForm);
        const err = document.getElementById("cp-error");
        err.classList.add("hidden");
        const res = await store.changePassword(fd.get("currentPassword"), fd.get("newPassword"));
        if (!res.ok) {
          err.textContent = res.error;
          err.classList.remove("hidden");
          return;
        }
        cpForm.reset();
        showToast("Password updated successfully.", "success");
      });
    }

    const loginForm = document.getElementById("login-form");
    if (loginForm) {
      loginForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(loginForm);
        const err = document.getElementById("login-error");
        err.classList.add("hidden");
        const res = await store.login(fd.get("email"), fd.get("password"));
        if (!res.ok) {
          err.textContent = res.error;
          err.classList.remove("hidden");
          return;
        }
        closeModal();
        showToast(`Welcome back, ${res.user.name}!`, "success");
        setView(res.user.role === "owner" ? "owner-dashboard" : "browse");
      });
    }

    const form = document.getElementById("signup-form");
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const role = fd.get("role");
        const extra = String(fd.get("extra") || "");
        const err = document.getElementById("signup-error");
        err.classList.add("hidden");
        const res = await store.signUpUser({
          name: fd.get("name"),
          email: fd.get("email"),
          password: fd.get("password"),
          role,
          neighborhood: role === "owner" ? extra : "",
          vehicle: role === "driver" ? extra : "",
          acceptTerms: Boolean(form.elements.acceptTerms && form.elements.acceptTerms.checked)
        });

        if (!res.ok) {
          err.textContent = res.error;
          err.classList.remove("hidden");
          return;
        }

        closeModal();
        showToast(`Account created! Welcome to ParkShare, ${res.user.name}!`, "success");
        setView(res.user.role === "owner" ? "list-space" : "browse");
      });
    }
  }

  function attachEditSpaceHandlers() {
    const closeBtn = document.getElementById("close-modal-btn");
    const cancelBtn = document.getElementById("cancel-edit-btn");
    if (closeBtn) closeBtn.addEventListener("click", closeModal);
    if (cancelBtn) cancelBtn.addEventListener("click", closeModal);

    const chk24 = document.getElementById("edit-24h");
    const hoursRow = document.getElementById("edit-hours-row");
    if (chk24 && hoursRow) {
      chk24.addEventListener("change", () => {
        hoursRow.classList.toggle("hidden", chk24.checked);
      });
    }

    const form = document.getElementById("edit-space-form");
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const is24 = Boolean(fd.get("is24Hours"));
        const from = is24 ? "00:00" : String(fd.get("availableFrom"));
        const to = is24 ? "23:59" : String(fd.get("availableTo"));
        if (!is24 && timeToMinutes(to) <= timeToMinutes(from)) {
          showToast("Closing time must be after opening time.", "error");
          return;
        }

        const res = await store.updateListing(String(fd.get("spaceId")), {
          title: String(fd.get("title")).trim(),
          address: String(fd.get("address")).trim(),
          hourlyPrice: Number(fd.get("hourlyPrice")),
          capacity: parseInt(fd.get("capacity"), 10),
          status: String(fd.get("status") || "approved"),
          is24Hours: is24,
          availableFrom: from,
          availableTo: to,
          instructions: String(fd.get("instructions") || "").trim()
        });
        if (!res.ok) {
          showToast(res.error || "Could not update space.", "error");
          return;
        }
        closeModal();
        showToast("Space availability and details updated.", "success");
      });
    }
  }

  function attachMainHandlers() {
    document.querySelectorAll("[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setView(btn.getAttribute("data-view"));
      });
    });

    const openAuthBtn = document.getElementById("open-auth-btn");
    if (openAuthBtn) {
      openAuthBtn.addEventListener("click", () => openAuthModal("driver", "login"));
    }

    const heroSignupBtn = document.getElementById("hero-signup-btn");
    if (heroSignupBtn) {
      heroSignupBtn.addEventListener("click", () => openAuthModal("owner", "signup"));
    }

    const openDriverLoginBtn = document.getElementById("open-driver-login-btn");
    if (openDriverLoginBtn) {
      openDriverLoginBtn.addEventListener("click", () => openAuthModal("driver", "login"));
    }

    const openDriverSignupBtn = document.getElementById("open-driver-signup-btn");
    if (openDriverSignupBtn) {
      openDriverSignupBtn.addEventListener("click", () => openAuthModal("driver", "signup"));
    }

    const openOwnerLoginBtn = document.getElementById("open-owner-login-btn");
    if (openOwnerLoginBtn) {
      openOwnerLoginBtn.addEventListener("click", () => openAuthModal("owner", "login"));
    }

    const heroScroll = document.getElementById("hero-scroll-search");
    if (heroScroll) {
      heroScroll.addEventListener("click", () => {
        const el = document.getElementById("search-filters");
        if (el) el.scrollIntoView({ behavior: "smooth" });
      });
    }

    document.querySelectorAll("[data-open-space]").forEach((btn) => {
      btn.addEventListener("click", () => openSpaceModal(btn.getAttribute("data-open-space")));
    });

    const qInput = document.getElementById("filter-query");
    const dInput = document.getElementById("filter-date");
    const sInput = document.getElementById("filter-start");
    const eInput = document.getElementById("filter-end");
    const pInput = document.getElementById("filter-price");
    const cInput = document.getElementById("filter-capacity");
    const sortInput = document.getElementById("filter-sort");

    if (qInput) {
      qInput.addEventListener("input", () => {
        uiState.filters.query = qInput.value;
        renderMainViewOnly(true);
      });
    }
    [
      [dInput, "date"],
      [sInput, "startTime"],
      [eInput, "endTime"],
      [pInput, "maxPrice"],
      [cInput, "minCapacity"],
      [sortInput, "sort"]
    ].forEach(([el, key]) => {
      if (el) {
        el.addEventListener("change", () => {
          uiState.filters[key] = el.value;
          renderMainViewOnly();
        });
      }
    });

    document.querySelectorAll("[data-filter-feature]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const feat = chip.getAttribute("data-filter-feature");
        const idx = uiState.filters.features.indexOf(feat);
        if (idx === -1) uiState.filters.features.push(feat);
        else uiState.filters.features.splice(idx, 1);
        renderMainViewOnly();
      });
    });

    const clearHandler = () => {
      uiState.filters = {
        query: "",
        maxPrice: "",
        date: offsetDate(1),
        startTime: "",
        endTime: "",
        minCapacity: "1",
        features: [],
        sort: "recommended"
      };
      renderMainViewOnly();
    };
    const clearBtn = document.getElementById("clear-filters-btn");
    const emptyClearBtn = document.getElementById("empty-clear-btn");
    if (clearBtn) clearBtn.addEventListener("click", clearHandler);
    if (emptyClearBtn) emptyClearBtn.addEventListener("click", clearHandler);

    document.querySelectorAll("[data-driver-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        uiState.driverTab = btn.getAttribute("data-driver-tab");
        renderMainViewOnly();
      });
    });

    document.querySelectorAll("[data-owner-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        uiState.ownerTab = btn.getAttribute("data-owner-tab");
        renderMainViewOnly();
      });
    });

    document.querySelectorAll("[data-booking-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bookingId = btn.getAttribute("data-booking-id");
        const nextStatus = btn.getAttribute("data-booking-action");
        const res = await store.updateBookingStatus(bookingId, nextStatus);
        if (res.ok) {
          const code = (res.booking && (res.booking.bookingCode || res.booking.id)) || bookingId;
          showToast(`Booking ${code} status updated to ${nextStatus}.`, "success");
        } else {
          showToast(res.error || "Could not update booking.", "error");
        }
      });
    });

    document.querySelectorAll("[data-toggle-space]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const spaceId = btn.getAttribute("data-toggle-space");
        const res = await store.toggleListingStatus(spaceId);
        if (res && res.ok) {
          showToast(`Listing is now ${res.listing.status}.`, "success");
        } else if (res && res.error) {
          showToast(res.error, "error");
        }
      });
    });

    document.querySelectorAll("[data-delete-space]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const spaceId = btn.getAttribute("data-delete-space");
        const res = await store.deleteListing(spaceId);
        if (res && res.ok) {
          showToast("Listing deleted.", "success");
        } else if (res && res.error) {
          showToast(res.error, "error");
        }
      });
    });

    document.querySelectorAll("[data-edit-space]").forEach((btn) => {
      btn.addEventListener("click", () => openEditSpaceModal(btn.getAttribute("data-edit-space")));
    });

    const switchSampleOwnerBtn = document.getElementById("switch-sample-owner-btn");
    if (switchSampleOwnerBtn) {
      switchSampleOwnerBtn.addEventListener("click", async () => {
        await store.switchUser("owner-maya");
        showToast("Switched to Maya Lin (Sample Owner).", "success");
      });
    }

    const switchSampleDriverBtn = document.getElementById("switch-sample-driver-btn");
    if (switchSampleDriverBtn) {
      switchSampleDriverBtn.addEventListener("click", async () => {
        await store.switchUser("driver-alex");
        showToast("Switched to Alex Kim (Sample Driver).", "success");
      });
    }

    const openOwnerSignupBtn = document.getElementById("open-owner-signup-btn");
    if (openOwnerSignupBtn) {
      openOwnerSignupBtn.addEventListener("click", () => openAuthModal("owner", "signup"));
    }

    attachListSpaceFormHandlers();
  }

  function attachListSpaceFormHandlers() {
    const form = document.getElementById("list-space-form");
    if (!form) return;

    const priceInput = document.getElementById("space-price");
    const previewBox = document.getElementById("list-earnings-preview");
    const updatePricePreview = () => {
      if (!priceInput || !previewBox) return;
      const hourly = Math.max(0, Number(priceInput.value) || 0);
      const feeHr = hourly * 0.1;
      const netHr = hourly * 0.9;
      const fourHr = calculateBookingPricing(hourly, "09:00", "13:00");
      previewBox.innerHTML = `
        <div class="earnings-line"><span>Hourly Rate</span><span>${escapeHtml(formatMoney(hourly))}/hr</span></div>
        <div class="earnings-line"><span>10% Platform Fee</span><span>-${escapeHtml(formatMoney(feeHr))}/hr</span></div>
        <div class="earnings-line total"><span>Your Net Hourly Rate</span><span>${escapeHtml(formatMoney(netHr))}/hr</span></div>
        <div class="earnings-line" style="margin-top:6px;"><span>Example 4-hr booking gross</span><span>${escapeHtml(formatMoney(fourHr.grossTotal))}</span></div>
        <div class="earnings-line total"><span>Est. 4-hr Owner Earnings</span><span>${escapeHtml(formatMoney(fourHr.ownerEarnings))}</span></div>
      `;
    };
    if (priceInput) priceInput.addEventListener("input", updatePricePreview);

    const chk24 = document.getElementById("space-24h");
    const hoursFields = document.getElementById("hours-range-fields");
    if (chk24 && hoursFields) {
      chk24.addEventListener("change", () => {
        hoursFields.classList.toggle("hidden", chk24.checked);
      });
    }

    const fileInput = document.getElementById("space-photo-upload");
    if (fileInput) {
      fileInput.addEventListener("change", () => {
        const allowedTypes = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);
        const files = Array.from(fileInput.files || []);
        for (const file of files) {
          if (uiState.listFormDraft.photos.length >= 6) {
            showToast("Maximum 6 photos allowed per listing.", "error");
            break;
          }
          if (!allowedTypes.has((file.type || "").toLowerCase())) {
            showToast(`Skipped "${file.name}": only PNG, JPEG, WebP, or GIF images are allowed.`, "error");
            continue;
          }
          if (file.size > 2 * 1024 * 1024) {
            showToast(`Skipped "${file.name}": photo must be 2 MB or smaller.`, "error");
            continue;
          }
          const reader = new FileReader();
          reader.onload = () => {
            if (typeof reader.result === "string" && uiState.listFormDraft.photos.length < 6) {
              uiState.listFormDraft.photos.push(safePhotoUrl(reader.result));
              refreshDraftPhotoPreviews();
            }
          };
          reader.readAsDataURL(file);
        }
        fileInput.value = "";
      });
    }

    document.querySelectorAll("[data-add-preset-photo]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-add-preset-photo");
        const found = PRESET_PHOTO_OPTIONS.find((p) => p.id === id);
        if (found) {
          uiState.listFormDraft.photos.push(found.url);
          refreshDraftPhotoPreviews();
        }
      });
    });

    bindRemoveDraftPhotoEvents();

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const publishBtn = document.getElementById("publish-space-btn");
      if (publishBtn) {
        publishBtn.disabled = true;
        publishBtn.textContent = "Publishing...";
      }

      const fd = new FormData(form);
      const features = fd.getAll("features").map(String);
      const res = await store.createListing({
        title: fd.get("title"),
        address: fd.get("address"),
        neighborhood: fd.get("neighborhood"),
        hourlyPrice: fd.get("hourlyPrice"),
        capacity: fd.get("capacity"),
        is24Hours: Boolean(fd.get("is24Hours")),
        availableFrom: fd.get("availableFrom"),
        availableTo: fd.get("availableTo"),
        vehicleSize: fd.get("vehicleSize"),
        features,
        description: fd.get("description"),
        instructions: fd.get("instructions"),
        photos: uiState.listFormDraft.photos.slice()
      });

      if (!res.ok) {
        const err = document.getElementById("list-form-error");
        err.textContent = res.error;
        err.classList.remove("hidden");
        if (publishBtn) {
          publishBtn.disabled = false;
          publishBtn.textContent = "Publish Parking Space";
        }
        return;
      }

      uiState.listFormDraft.photos = [PRESET_PHOTO_OPTIONS[1].url];
      showToast(`"${res.listing.title}" is now published!`, "success");
      setView("owner-dashboard");
    });
  }

  function refreshDraftPhotoPreviews() {
    const grid = document.getElementById("list-photo-previews");
    if (!grid) return;
    grid.innerHTML = uiState.listFormDraft.photos
      .map(
        (url, idx) => `
          <div class="photo-thumb-wrap">
            <img src="${escapeHtml(safePhotoUrl(url))}" alt="Selected space photo ${idx + 1}" />
            <button type="button" class="photo-remove-btn" data-remove-draft-photo="${idx}" title="Remove photo">×</button>
          </div>
        `
      )
      .join("");
    bindRemoveDraftPhotoEvents();
  }

  function bindRemoveDraftPhotoEvents() {
    document.querySelectorAll("[data-remove-draft-photo]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-remove-draft-photo"));
        uiState.listFormDraft.photos.splice(idx, 1);
        refreshDraftPhotoPreviews();
      });
    });
  }

  function renderMainViewOnly(preserveSearchFocus) {
    const main = document.getElementById("main-content");
    if (!main) return;

    let activeSelectionStart = null;
    if (preserveSearchFocus) {
      const q = document.getElementById("filter-query");
      if (q && document.activeElement === q) {
        activeSelectionStart = q.selectionStart;
      }
    }

    if (uiState.view === "browse") {
      main.innerHTML = renderBrowseView();
    } else if (uiState.view === "driver-dashboard") {
      main.innerHTML = renderDriverDashboard();
    } else if (uiState.view === "owner-dashboard") {
      main.innerHTML = renderOwnerDashboard();
    } else if (uiState.view === "list-space") {
      main.innerHTML = renderListSpaceView();
    }

    attachMainHandlers();

    if (preserveSearchFocus && activeSelectionStart !== null) {
      const qNew = document.getElementById("filter-query");
      if (qNew) {
        qNew.focus();
        qNew.setSelectionRange(activeSelectionStart, activeSelectionStart);
      }
    }
  }

  function renderAll() {
    updateModeBanner();
    renderHeaderActions();
    updateNavHighlight();
    renderMainViewOnly(false);
    renderModal();
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const brand = document.getElementById("brand-logo");
    if (brand) {
      brand.addEventListener("click", (e) => {
        e.preventDefault();
        setView("browse");
      });
    }

    const resetBtn = document.getElementById("reset-demo-btn");
    if (resetBtn) {
      resetBtn.addEventListener("click", async () => {
        const res = await store.resetDemoData();
        if (res && !res.ok) {
          showToast(res.error || "Could not reset sample data.", "error");
          return;
        }
        showToast("Sample listings, bookings, and users restored in local database.", "success");
      });
    }

    const modalRoot = document.getElementById("modal-root");
    if (modalRoot) {
      modalRoot.addEventListener("click", (e) => {
        if (e.target === modalRoot) closeModal();
      });
    }

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && uiState.modal) {
        closeModal();
      }
    });

    store.subscribe(() => {
      renderAll();
    });

    renderAll();
    await store.init();
  });
})(window);
