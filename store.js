(function (global) {
  "use strict";

  const STORAGE_KEY = "parkshare_state_v1";
  const PLATFORM_FEE_RATE = 0.1;

  function roundCurrency(value) {
    return Math.round((Number(value) + Number.EPSILON) * 100) / 100;
  }

  function timeToMinutes(timeStr) {
    if (!timeStr || typeof timeStr !== "string" || !timeStr.includes(":")) return null;
    const parts = timeStr.split(":");
    const h = Number(parts[0]);
    const m = Number(parts[1]);
    if (Number.isNaN(h) || Number.isNaN(m)) return null;
    return h * 60 + m;
  }

  function formatTime12h(timeStr) {
    const mins = timeToMinutes(timeStr);
    if (mins === null) return timeStr || "";
    const h24 = Math.floor(mins / 60) % 24;
    const m = mins % 60;
    const period = h24 >= 12 ? "PM" : "AM";
    const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
    return `${h12}:${String(m).padStart(2, "0")} ${period}`;
  }

  function formatMoney(amount) {
    return "₹" + roundCurrency(amount).toFixed(2);
  }

  function isLotApproved(listing) {
    return listing && (listing.status === "approved" || listing.status === "active");
  }

  const COMMON_WEAK_PASSWORDS = new Set([
    "password@1", "password@123", "password#1", "admin@123", "welcome@1",
    "qwerty@123", "12345678a!", "parkshare@1", "parkshare#1", "test@1234"
  ]);

  function validatePasswordStrength(password) {
    if (typeof password !== "string" || password.length < 8) {
      return "Password must be at least 8 characters long.";
    }
    if (password.length > 128) {
      return "Password must not exceed 128 characters.";
    }
    if (COMMON_WEAK_PASSWORDS.has(password.toLowerCase())) {
      return "Please choose a less common password.";
    }
    if (!/[A-Z]/.test(password)) {
      return "Password must include at least one uppercase letter.";
    }
    if (!/[a-z]/.test(password)) {
      return "Password must include at least one lowercase letter.";
    }
    if (!/[0-9]/.test(password)) {
      return "Password must include at least one number.";
    }
    if (!/[^A-Za-z0-9]/.test(password)) {
      return "Password must include at least one special character (e.g., !@#$%).";
    }
    return null;
  }

  function calculateBookingPricing(hourlyPrice, startTime, endTime) {
    const startMins = timeToMinutes(startTime);
    const endMins = timeToMinutes(endTime);
    if (startMins === null || endMins === null || endMins <= startMins) {
      return {
        valid: false,
        error: "End time must be after start time.",
        hours: 0,
        grossTotal: 0,
        platformFee: 0,
        ownerEarnings: 0
      };
    }

    const hours = roundCurrency((endMins - startMins) / 60);
    if (hours < 0.5) {
      return {
        valid: false,
        error: "Minimum booking duration is 30 minutes.",
        hours,
        grossTotal: 0,
        platformFee: 0,
        ownerEarnings: 0
      };
    }

    const grossTotal = roundCurrency(hours * Number(hourlyPrice));
    const platformFee = roundCurrency(grossTotal * PLATFORM_FEE_RATE);
    const ownerEarnings = roundCurrency(grossTotal - platformFee);

    return {
      valid: true,
      error: null,
      hours,
      grossTotal,
      platformFee,
      ownerEarnings
    };
  }

  function cloneInitialState() {
    return JSON.parse(JSON.stringify(global.ParkShareData.INITIAL_DATA));
  }

  class ParkShareStore {
    constructor() {
      this.listeners = [];
      this.dbMode = "browser"; // "sqlite" when server.py API is reachable, else "browser"
      this.demoSeed = true;
      this.state = this.loadFallbackState();
    }

    loadFallbackState() {
      try {
        const raw = global.localStorage.getItem(STORAGE_KEY);
        if (!raw) {
          const initial = cloneInitialState();
          initial.occupiedSlots = [];
          this.persistFallback(initial);
          return initial;
        }
        const parsed = JSON.parse(raw);
        if (!parsed || !Array.isArray(parsed.users) || !Array.isArray(parsed.listings) || !Array.isArray(parsed.bookings)) {
          throw new Error("Invalid state");
        }
        parsed.occupiedSlots = Array.isArray(parsed.occupiedSlots) ? parsed.occupiedSlots : [];
        return parsed;
      } catch (_err) {
        const initial = cloneInitialState();
        initial.occupiedSlots = [];
        this.persistFallback(initial);
        return initial;
      }
    }

    persistFallback(stateToSave) {
      if (this.dbMode === "sqlite") return;
      try {
        global.localStorage.setItem(STORAGE_KEY, JSON.stringify(stateToSave || this.state));
      } catch (_err) {
        // Ignore storage quota errors
      }
    }

    subscribe(fn) {
      this.listeners.push(fn);
      return () => {
        this.listeners = this.listeners.filter((item) => item !== fn);
      };
    }

    notify() {
      this.persistFallback(this.state);
      this.listeners.forEach((fn) => fn(this.state));
    }

    isSqliteMode() {
      return this.dbMode === "sqlite";
    }

    async apiRequest(path, options) {
      const opts = Object.assign({ credentials: "same-origin", headers: {} }, options || {});
      opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers);
      const res = await global.fetch(path, opts);
      const data = await res.json();
      return { status: res.status, data };
    }

    applyServerState(data) {
      this.state = {
        me: data.me || null,
        currentUserId: data.me ? data.me.id : null,
        users: Array.isArray(data.users) ? data.users : [],
        listings: Array.isArray(data.listings) ? data.listings : [],
        bookings: Array.isArray(data.bookings) ? data.bookings : [],
        occupied: Array.isArray(data.occupied) ? data.occupied : []
      };
    }

    async init() {
      const canFetch = typeof global.fetch === "function" && global.location && /^https?:$/i.test(global.location.protocol);
      if (!canFetch) {
        this.dbMode = "browser";
        this.notify();
        return;
      }

      try {
        const health = await global.fetch("/api/health", { credentials: "same-origin" });
        if (!health.ok) throw new Error("Local API unavailable");
        const healthJson = await health.json();
        if (!healthJson || !healthJson.ok) throw new Error("Local API invalid");

        this.demoSeed = Boolean(healthJson.demoSeed);
        if (this.demoSeed) {
          try {
            await this.apiRequest("/api/seed", {
              method: "POST",
              body: JSON.stringify(cloneInitialState())
            });
          } catch (_seedErr) {
            // Ignore seed errors
          }
        }

        const { data } = await this.apiRequest("/api/state", { method: "GET" });
        if (data && data.ok) {
          this.dbMode = "sqlite";
          this.applyServerState(data);
          this.notify();
          return;
        }
      } catch (_err) {
        this.dbMode = "browser";
      }
      this.notify();
    }

    async syncFromSqlite() {
      if (this.dbMode !== "sqlite") return;
      const { data } = await this.apiRequest("/api/state", { method: "GET" });
      if (data && data.ok) {
        this.applyServerState(data);
      }
    }

    async resetDemoData() {
      if (this.dbMode === "sqlite") {
        const seedPayload = cloneInitialState();
        const { data } = await this.apiRequest("/api/reset", {
          method: "POST",
          body: JSON.stringify(seedPayload)
        });
        if (!data || !data.ok) {
          return data || { ok: false, error: "Could not reset sample data." };
        }
        this.applyServerState(data);
        this.notify();
        return { ok: true };
      }

      this.state = cloneInitialState();
      this.state.occupiedSlots = [];
      this.notify();
      return { ok: true };
    }

    getCurrentUser() {
      if (this.dbMode === "sqlite") {
        return this.state.me || null;
      }
      return this.state.users.find((u) => u.id === this.state.currentUserId) || null;
    }

    getUserById(userId) {
      return this.state.users.find((u) => u.id === userId) || null;
    }

    async switchUser(userId) {
      // Disabled in authenticated SQLite mode so users cannot impersonate another account
      if (this.dbMode === "sqlite") return null;
      const target = this.getUserById(userId);
      if (!target) return null;
      this.state.currentUserId = target.id;
      this.notify();
      return target;
    }

    async signUpUser(payload) {
      const name = (payload.name || "").trim();
      const email = (payload.email || "").trim().toLowerCase();
      const password = String(payload.password || "");
      const role = payload.role === "owner" ? "owner" : payload.role === "driver" ? "driver" : "";

      if (!name || !email) {
        return { ok: false, error: "Please enter your name and email address." };
      }
      if (!role) {
        return { ok: false, error: "Please choose whether you are registering as a driver or parking owner." };
      }

      const pwError = validatePasswordStrength(password);
      if (pwError) {
        return { ok: false, error: pwError };
      }
      if (payload.acceptTerms !== true) {
        return { ok: false, error: "Please confirm you are 18+ and agree to the Terms to create an account." };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest("/api/signup", {
          method: "POST",
          body: JSON.stringify({
            name,
            email,
            password,
            role,
            neighborhood: (payload.neighborhood || "").trim(),
            vehicle: (payload.vehicle || "").trim(),
            acceptTerms: true
          })
        });
        if (!data || !data.ok) return data || { ok: false, error: "Sign up failed." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      const existing = this.state.users.find((u) => u.email.toLowerCase() === email);
      if (existing) {
        return { ok: false, error: "An account with this email address already exists. Please log in instead." };
      }

      const newUser = {
        id: `${role}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        name,
        email,
        role,
        neighborhood: (payload.neighborhood || "").trim(),
        vehicle: (payload.vehicle || "").trim(),
        joinedAt: global.ParkShareData.offsetDate(0)
      };

      this.state.users.push(newUser);
      this.state.currentUserId = newUser.id;
      this.notify();
      return { ok: true, user: newUser };
    }

    async loginUser(email, password) {
      const cleanEmail = String(email || "").trim().toLowerCase();
      const pw = String(password || "");
      if (!cleanEmail || !pw) {
        return { ok: false, error: "Please enter both email and password." };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest("/api/login", {
          method: "POST",
          body: JSON.stringify({ email: cleanEmail, password: pw })
        });
        if (!data || !data.ok) {
          return data || { ok: false, error: "Invalid email or password." };
        }
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      return { ok: false, error: "Email/password login requires running the local Python server (server.py)." };
    }

    async logoutUser() {
      if (this.dbMode === "sqlite") {
        await this.apiRequest("/api/logout", { method: "POST", body: JSON.stringify({}) });
        await this.syncFromSqlite();
        this.notify();
        return { ok: true };
      }
      this.state.currentUserId = null;
      this.notify();
      return { ok: true };
    }

    async changePassword(currentPassword, newPassword) {
      const pwErr = validatePasswordStrength(String(newPassword || ""));
      if (pwErr) return { ok: false, error: pwErr };

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest("/api/password/change", {
          method: "POST",
          body: JSON.stringify({ currentPassword, newPassword })
        });
        return data || { ok: false, error: "Could not update password." };
      }
      return { ok: false, error: "Password updates require running the local Python server (server.py)." };
    }

    getListings() {
      return this.state.listings;
    }

    getListingById(spaceId) {
      return this.state.listings.find((s) => s.id === spaceId) || null;
    }

    isTimeWithinListingHours(listing, startTime, endTime) {
      if (listing.is24Hours) return true;
      const availStart = timeToMinutes(listing.availableFrom);
      const availEnd = timeToMinutes(listing.availableTo);
      const reqStart = timeToMinutes(startTime);
      const reqEnd = timeToMinutes(endTime);
      if (availStart === null || availEnd === null || reqStart === null || reqEnd === null) {
        return false;
      }
      return reqStart >= availStart && reqEnd <= availEnd;
    }

    async login(email, password) {
      return this.loginUser(email, password);
    }

    async logout() {
      return this.logoutUser();
    }

    getOccupiedWindowsForSpaceDate(spaceId, date) {
      if (this.dbMode === "sqlite") {
        return (this.state.occupied || []).filter(
          (s) => s.spaceId === spaceId && s.date === date
        );
      }
      return this.state.bookings.filter(
        (b) => b.spaceId === spaceId && b.date === date && (b.status === "pending" || b.status === "approved")
      );
    }

    getOverlappingBookingsCount(spaceId, date, startTime, endTime) {
      const reqStart = timeToMinutes(startTime);
      const reqEnd = timeToMinutes(endTime);
      if (!date || reqStart === null || reqEnd === null) return 0;

      const events = [];
      for (const slot of this.getOccupiedWindowsForSpaceDate(spaceId, date)) {
        const s = timeToMinutes(slot.startTime);
        const e = timeToMinutes(slot.endTime);
        if (s === null || e === null) continue;
        const cs = Math.max(s, reqStart);
        const ce = Math.min(e, reqEnd);
        if (cs < ce) {
          events.push([cs, 1], [ce, -1]);
        }
      }
      events.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      let curr = 0;
      let peak = 0;
      for (const [, delta] of events) {
        curr += delta;
        if (curr > peak) peak = curr;
      }
      return peak;
    }

    checkAvailability(spaceId, date, startTime, endTime) {
      const listing = this.getListingById(spaceId);
      if (!listing) return { available: false, remainingSpots: 0, reason: "Listing not found." };
      if (!isLotApproved(listing)) {
        return { available: false, remainingSpots: 0, reason: "This space is currently paused by the owner." };
      }

      const pricing = calculateBookingPricing(listing.hourlyPrice, startTime, endTime);
      if (!pricing.valid) {
        return { available: false, remainingSpots: 0, reason: pricing.error };
      }

      if (!this.isTimeWithinListingHours(listing, startTime, endTime)) {
        return {
          available: false,
          remainingSpots: 0,
          reason: `Available hours for this space are ${formatTime12h(listing.availableFrom)} – ${formatTime12h(listing.availableTo)}.`
        };
      }

      const used = this.getOverlappingBookingsCount(spaceId, date, startTime, endTime);
      const remainingSpots = Math.max(0, Number(listing.capacity) - used);
      if (remainingSpots <= 0) {
        return {
          available: false,
          remainingSpots: 0,
          reason: "All spots at this location are already requested or booked for that time window."
        };
      }

      return {
        available: true,
        remainingSpots,
        reason: null,
        pricing
      };
    }

    async createListing(payload) {
      const user = this.getCurrentUser();
      if (!user || user.role !== "owner") {
        return { ok: false, error: "Please log in or sign up as an Owner to list a space." };
      }

      const title = (payload.title || "").trim();
      const address = (payload.address || "").trim();
      const hourlyPrice = roundCurrency(payload.hourlyPrice);
      const capacity = parseInt(payload.capacity, 10);
      const is24Hours = Boolean(payload.is24Hours);
      const availableFrom = is24Hours ? "00:00" : payload.availableFrom;
      const availableTo = is24Hours ? "23:59" : payload.availableTo;

      if (!title || !address) {
        return { ok: false, error: "Title and street address are required." };
      }
      if (Number.isNaN(hourlyPrice) || hourlyPrice <= 0) {
        return { ok: false, error: "Hourly price must be greater than ₹0." };
      }
      if (Number.isNaN(capacity) || capacity < 1) {
        return { ok: false, error: "Capacity must be at least 1 spot." };
      }
      if (!is24Hours && timeToMinutes(availableTo) <= timeToMinutes(availableFrom)) {
        return { ok: false, error: "Closing time must be after opening time (or enable 24/7)." };
      }

      const photos = Array.isArray(payload.photos) && payload.photos.length > 0
        ? payload.photos
        : [global.ParkShareData.SAMPLE_PHOTOS.drivewaySunny];

      const cleanPayload = {
        title,
        address,
        neighborhood: (payload.neighborhood || address.split(",").slice(-1)[0] || "Local Area").trim(),
        hourlyPrice,
        availableFrom,
        availableTo,
        is24Hours,
        capacity,
        vehicleSize: payload.vehicleSize || "Any Standard Vehicle",
        features: Array.isArray(payload.features) ? payload.features : [],
        description: (payload.description || "").trim() || "Convenient private parking space shared on ParkShare.",
        instructions: (payload.instructions || "").trim() || "Arrival instructions will be visible upon approval.",
        photos
      };

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest("/api/listings", {
          method: "POST",
          body: JSON.stringify(cleanPayload)
        });
        if (!data || !data.ok) return data || { ok: false, error: "Could not publish listing." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      const newSpace = Object.assign(
        {
          id: `space-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          ownerId: user.id,
          ownerName: user.name,
          status: "approved",
          rating: 5.0,
          reviewCount: 0
        },
        cleanPayload
      );

      this.state.listings.unshift(newSpace);
      this.notify();
      return { ok: true, listing: newSpace };
    }

    async updateListing(spaceId, updates) {
      const user = this.getCurrentUser();
      const existing = this.getListingById(spaceId);
      if (!existing) return { ok: false, error: "Listing not found." };
      if (!user || existing.ownerId !== user.id) {
        return { ok: false, error: "Owners can manage only their own listings." };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest(`/api/listings/${encodeURIComponent(spaceId)}`, {
          method: "PATCH",
          body: JSON.stringify(updates)
        });
        if (!data || !data.ok) return data || { ok: false, error: "Could not update listing." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      const idx = this.state.listings.findIndex((s) => s.id === spaceId);
      this.state.listings[idx] = Object.assign({}, this.state.listings[idx], updates);
      this.notify();
      return { ok: true, listing: this.state.listings[idx] };
    }

    async deleteListing(spaceId) {
      const user = this.getCurrentUser();
      const existing = this.getListingById(spaceId);
      if (!existing) return { ok: false, error: "Listing not found." };
      if (!user || existing.ownerId !== user.id) {
        return { ok: false, error: "Owners can delete only their own listings." };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest(`/api/listings/${encodeURIComponent(spaceId)}`, {
          method: "DELETE"
        });
        if (!data || !data.ok) return data || { ok: false, error: "Could not delete listing." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      this.state.listings = this.state.listings.filter((s) => s.id !== spaceId);
      this.state.bookings = this.state.bookings.filter((b) => b.spaceId !== spaceId);
      this.notify();
      return { ok: true };
    }

    async toggleListingStatus(spaceId) {
      const listing = this.getListingById(spaceId);
      if (!listing) return { ok: false, error: "Listing not found." };
      const nextStatus = isLotApproved(listing) ? "paused" : "approved";
      return this.updateListing(spaceId, { status: nextStatus });
    }

    async createBooking(payload) {
      const user = this.getCurrentUser();
      if (!user) {
        return { ok: false, error: "Please log in or sign up to request a booking." };
      }

      const listing = this.getListingById(payload.spaceId);
      if (!listing) return { ok: false, error: "Parking space not found." };
      if (!payload.date) return { ok: false, error: "Please choose a booking date." };

      const availability = this.checkAvailability(payload.spaceId, payload.date, payload.startTime, payload.endTime);
      if (!availability.available) {
        return { ok: false, error: availability.reason };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest("/api/bookings", {
          method: "POST",
          body: JSON.stringify(payload)
        });
        if (!data || !data.ok) return data || { ok: false, error: "Could not create booking." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      const pricing = availability.pricing;
      const code = `BK-${Math.floor(1000 + Math.random() * 9000)}`;
      const newBooking = {
        id: code,
        bookingCode: code,
        spaceId: listing.id,
        driverId: user.id,
        driverName: user.name,
        ownerId: listing.ownerId,
        date: payload.date,
        startTime: payload.startTime,
        endTime: payload.endTime,
        hours: pricing.hours,
        hourlyPrice: listing.hourlyPrice,
        grossTotal: pricing.grossTotal,
        platformFee: pricing.platformFee,
        ownerEarnings: pricing.ownerEarnings,
        vehicleNote: (payload.vehicleNote || user.vehicle || "Standard Passenger Car").trim(),
        paymentMethod: payload.paymentMethod || "Demo Wallet (Simulated)",
        paymentStatus: "simulated",
        status: "pending",
        createdAt: global.ParkShareData.offsetDate(0)
      };

      this.state.bookings.unshift(newBooking);
      this.notify();
      return { ok: true, booking: newBooking };
    }

    async updateBookingStatus(bookingId, newStatus) {
      const idx = this.state.bookings.findIndex((b) => b.id === bookingId);
      if (idx === -1) return { ok: false, error: "Booking not found." };
      const allowed = ["pending", "approved", "declined", "cancelled", "completed"];
      if (!allowed.includes(newStatus)) {
        return { ok: false, error: "Invalid booking status." };
      }

      if (this.dbMode === "sqlite") {
        const { data } = await this.apiRequest(`/api/bookings/${encodeURIComponent(bookingId)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: newStatus })
        });
        if (!data || !data.ok) return data || { ok: false, error: "Could not update booking." };
        await this.syncFromSqlite();
        this.notify();
        return data;
      }

      this.state.bookings[idx] = Object.assign({}, this.state.bookings[idx], { status: newStatus });
      this.notify();
      return { ok: true, booking: this.state.bookings[idx] };
    }

    getBookingsForDriver(driverId) {
      return this.state.bookings.filter((b) => b.driverId === driverId);
    }

    getBookingsForOwner(ownerId) {
      return this.state.bookings.filter((b) => b.ownerId === ownerId);
    }

    getOwnerEarningsSummary(ownerId) {
      const bookings = this.getBookingsForOwner(ownerId);
      let confirmedGross = 0;
      let confirmedFee = 0;
      let confirmedNet = 0;
      let pendingGross = 0;
      let pendingFee = 0;
      let pendingNet = 0;

      bookings.forEach((b) => {
        if (b.status === "approved" || b.status === "completed") {
          confirmedGross += Number(b.grossTotal);
          confirmedFee += Number(b.platformFee);
          confirmedNet += Number(b.ownerEarnings);
        } else if (b.status === "pending") {
          pendingGross += Number(b.grossTotal);
          pendingFee += Number(b.platformFee);
          pendingNet += Number(b.ownerEarnings);
        }
      });

      return {
        confirmedGross: roundCurrency(confirmedGross),
        confirmedFee: roundCurrency(confirmedFee),
        confirmedNet: roundCurrency(confirmedNet),
        pendingGross: roundCurrency(pendingGross),
        pendingFee: roundCurrency(pendingFee),
        pendingNet: roundCurrency(pendingNet)
      };
    }
  }

  global.ParkShareUtils = {
    PLATFORM_FEE_RATE,
    roundCurrency,
    timeToMinutes,
    formatTime12h,
    formatMoney,
    isLotApproved,
    validatePasswordStrength,
    calculateBookingPricing
  };

  global.parkShareStore = new ParkShareStore();
})(window);
