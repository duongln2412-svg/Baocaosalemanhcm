/**
 * Dashboard Báo cáo Kinh doanh — Tương tác Alpine.js, Sorting, Search,
 * Pagination, Spotlight Hover, KPI Count-Up Animation & Chart.js
 */

// Giữ instance Chart.js ngoài reactive Proxy của Alpine để tránh lỗi xung đột Proxy
const _chartInstances = {};

function businessDashboard(initialAuth = {}) {
  return {
    // Phân quyền Admin / Người xem
    auth: {
      is_admin: Boolean(initialAuth.is_admin),
      role: initialAuth.is_admin ? 'admin' : 'viewer',
      username: initialAuth.username || null,
    },
    loginModalOpen: false,
    loginLoading: false,
    loginError: '',
    showPassword: false,
    loginForm: { username: 'admin', password: '' },

    // Quyền truy cập Tab Kết Quả CN 2026 (bảo vệ bằng mật khẩu riêng)
    cn2026Unlocked: Boolean(initialAuth.cn2026_unlocked),
    cn2026Password: '',
    cn2026ShowPassword: false,
    cn2026UnlockLoading: false,
    cn2026UnlockError: '',

    // Điều hướng & UI state
    activeTab: 'cn2026',
    sidebarOpen: false,
    salemanMenuExpanded: true,
    branchDropdownOpen: false,
    showBranchSubtotals: true,
    initialized: false,
    loading: false,
    refreshing: false,
    activePreset: 'month',
    expandedProvinces: {},

    // Trạng thái Upload Data INT / Data FPL
    uploadPanelOpen: false,
    uploading: false,
    uploadFiles: { int: null, fpl: null },
    dragOver: { int: false, fpl: false },
    uploadResults: [],

    toast: { visible: false, message: '', type: 'info', timer: null },

    // Dữ liệu nguồn & siêu dữ liệu
    availableBranches: [],
    metaDefaults: { date_from: '', date_to: '' },
    status: {
      mode: 'demo',
      is_demo: true,
      last_loaded_at: null,
      warnings: [],
      error_message: null,
      record_counts: {},
      staged_products: [],
    },

    // Bộ lọc đang áp dụng và bộ lọc nháp trên form
    filters: {
      branches: [],
      date_from: '',
      date_to: '',
      product: 'INT',
      date_basis: 'created',
    },
    draftFilters: {
      branches: [],
      date_from: '',
      date_to: '',
      product: 'INT',
      date_basis: 'created',
    },

    datePresets: [
      { id: 'today', label: 'Hôm nay' },
      { id: 'week', label: 'Tuần này' },
      { id: 'month', label: 'Tháng này' },
      { id: 'prev_month', label: 'Tháng trước' },
    ],

    // Dữ liệu payload từ FastAPI
    dateColumns: [],
    prevDateFrom: '',
    prevDateTo: '',
    prepaidColumns: [1],
    packageColumns: [],
    kpi: {
      total_pttb: 0,
      total_plan: 0,
      completion_rate: 0,
      online_count: 0,
      normal_count: 0,
      terminated_count: 0,
      hcm_total: 0,
      hcm_ratio: 0,
      province_total: 0,
      total_revenue: 0,
      prev_total_pttb: 0,
      pttb_mom_diff: 0,
      pttb_mom_pct: null,
    },
    animatedKpi: {
      total_pttb: 0,
      total_plan: 0,
      completion_rate: 0,
      online_count: 0,
      normal_count: 0,
      terminated_count: 0,
      hcm_total: 0,
    },
    pkdTables: {},
    salemanTables: {},
    cn2026Data: {},
    cn2026ChartBranch: 'ALL',
    cn2026Table1Branch: 'ALL',
    getCn2026TablesMeta() {
      if (this.filters.product === 'FPL') {
        return [
          {
            stateId: 'cn1',
            dataKey: 'table1',
            exportKey: 'cn2026_table1',
            num: 1,
            shortTitle: 'Gross FPT Play theo HĐ (CN bán)',
            title: 'Kết Quả Gross FPT Play theo Hợp đồng (CN bán)',
            desc: 'Số liệu Thực hiện (gid=495710582) so với Kế hoạch (gid=476746333). Hoàn thành ≥100% xanh lá, <100% đỏ • Hạng 1 cao nhất.',
            inverse: false,
          },
          {
            stateId: 'cn2',
            dataKey: 'table2',
            exportKey: 'cn2026_table2',
            num: 2,
            shortTitle: 'Rời mạng FPT Play theo HĐ (CNQL)',
            title: 'Kết Quả Rời mạng FPT Play theo Hợp đồng (CNQL)',
            desc: 'Số liệu Rời mạng thực hiện vs Kế hoạch (CNQL). ≥100% đỏ, <100% xanh lá • Hạng 1 thấp nhất.',
            inverse: true,
          },
          {
            stateId: 'cn3',
            dataKey: 'table3',
            exportKey: 'cn2026_table3',
            num: 3,
            shortTitle: 'Net FPT Play theo HĐ (CN bán)',
            title: 'Kết Quả Net FPT Play theo Hợp đồng (CN bán)',
            desc: 'Số liệu Net FPT Play theo Hợp đồng (CN bán) so với Kế hoạch. Hoàn thành ≥100% xanh lá, <100% đỏ • Hạng 1 cao nhất.',
            inverse: false,
          },
        ];
      }
      return [
        {
          stateId: 'cn1',
          dataKey: 'table1',
          exportKey: 'cn2026_table1',
          num: 1,
          shortTitle: 'Gross Internet (CN Bán)',
          title: 'Kết Quả Gross Internet (CN Bán)',
          desc: 'Số liệu Thực hiện (gid=495710582) so với Kế hoạch (gid=476746333). Hoàn thành ≥100% xanh lá, <100% đỏ • Hạng 1 cao nhất.',
          inverse: false,
        },
        {
          stateId: 'cn2',
          dataKey: 'table2',
          exportKey: 'cn2026_table2',
          num: 2,
          shortTitle: 'Rời mạng Internet (CNQL)',
          title: 'Kết Quả Rời mạng Internet (CNQL)',
          desc: 'Số liệu Rời mạng thực hiện vs Kế hoạch (CNQL). ≥100% đỏ, <100% xanh lá • Hạng 1 thấp nhất.',
          inverse: true,
        },
        {
          stateId: 'cn3',
          dataKey: 'table3',
          exportKey: 'cn2026_table3',
          num: 3,
          shortTitle: 'Net Internet (CN Bán)',
          title: 'Kết Quả Net Internet (CN Bán)',
          desc: 'Số liệu Net Internet (CN Bán) so với Kế hoạch. Hoàn thành ≥100% xanh lá, <100% đỏ • Hạng 1 cao nhất.',
          inverse: false,
        },
        {
          stateId: 'cn4',
          dataKey: 'table4',
          exportKey: 'cn2026_table4',
          num: 4,
          shortTitle: 'Camera (thiết bị) theo CN bán',
          title: 'Kết Quả Camera (thiết bị) theo CN bán',
          desc: 'Số liệu Camera (thiết bị) theo CN bán so với Kế hoạch. Hoàn thành ≥100% xanh lá, <100% đỏ • Hạng 1 cao nhất.',
          inverse: false,
        },
      ];
    },
    chartsData: {},

    // Trạng thái sort / search / phân trang độc lập cho từng bảng
    tableState: {
      pkd1: { search: '', sortKey: 'branch_code', sortDir: 'asc', page: 1, pageSize: 500 },
      pkd2: { search: '', sortKey: 'branch_code', sortDir: 'asc', page: 1, pageSize: 500 },
      pkd3: { search: '', sortKey: 'branch_code', sortDir: 'asc', page: 1, pageSize: 500 },
      pkd4: { search: '', sortKey: 'branch_code', sortDir: 'asc', page: 1, pageSize: 500 },
      sm1: { search: '', sortKey: 'total_pttb', sortDir: 'desc', page: 1, pageSize: 25 },
      sm2: { search: '', sortKey: 'total_pttb', sortDir: 'desc', page: 1, pageSize: 25 },
      sm3: { search: '', sortKey: 'total_pttb', sortDir: 'desc', page: 1, pageSize: 25 },
      sm4: { search: '', sortKey: 'total_revenue', sortDir: 'desc', page: 1, pageSize: 25 },
      sm5: { search: '', sortKey: 'total_pttb', sortDir: 'desc', page: 1, pageSize: 25 },
      cn1: { search: '', sortKey: 'rank', sortDir: 'asc', page: 1, pageSize: 100 },
      cn2: { search: '', sortKey: 'rank', sortDir: 'asc', page: 1, pageSize: 100 },
      cn3: { search: '', sortKey: 'rank', sortDir: 'asc', page: 1, pageSize: 100 },
      cn4: { search: '', sortKey: 'rank', sortDir: 'asc', page: 1, pageSize: 100 },
    },

    // =========================================================================
    // KHỞI TẠO & GỌI API
    // =========================================================================
    async init() {
      await Promise.all([this.loadAuthStatus(), this.loadMeta(), this.fetchDashboard()]);
      this.initialized = true;
    },

    async loadAuthStatus() {
      try {
        const res = await fetch('/api/auth/me');
        if (!res.ok) return;
        const data = await res.json();
        this.auth = {
          is_admin: Boolean(data.is_admin),
          role: data.role || (data.is_admin ? 'admin' : 'viewer'),
          username: data.username || null,
        };
        if (!this.auth.is_admin) {
          this.uploadPanelOpen = false;
        }
      } catch (_) {
        // Giữ nguyên trạng thái phân quyền ban đầu
      }
    },

    openLoginModal() {
      this.loginError = '';
      this.loginForm.password = '';
      this.showPassword = false;
      this.loginModalOpen = true;
    },

    async submitAdminLogin() {
      this.loginLoading = true;
      this.loginError = '';
      try {
        const res = await fetch('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            username: this.loginForm.username,
            password: this.loginForm.password,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || 'Đăng nhập thất bại');
        }
        this.auth = {
          is_admin: true,
          role: 'admin',
          username: data.username || this.loginForm.username,
        };
        this.loginModalOpen = false;
        this.loginForm.password = '';
        this.showToast(`Đã đăng nhập quyền Admin (${this.auth.username}).`);
      } catch (err) {
        this.loginError = err.message || 'Sai tên đăng nhập hoặc mật khẩu.';
      } finally {
        this.loginLoading = false;
      }
    },

    async logoutAdmin() {
      try {
        await fetch('/api/auth/logout', { method: 'POST' });
      } catch (_) {
        // Bỏ qua lỗi mạng khi đăng xuất
      }
      this.auth = { is_admin: false, role: 'viewer', username: null };
      this.uploadPanelOpen = false;
      this.uploadResults = [];
      this.clearUploadFile('int');
      this.clearUploadFile('fpl');
      this.showToast('Đã đăng xuất về chế độ Người xem.');
    },

    async unlockCn2026() {
      this.cn2026UnlockLoading = true;
      this.cn2026UnlockError = '';
      try {
        const res = await fetch('/api/auth/cn2026/unlock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ password: this.cn2026Password }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || 'Mật khẩu không chính xác.');
        }
        this.cn2026Unlocked = true;
        this.cn2026Password = '';
        await this.fetchDashboard();
        this.showToast('Đã mở khóa quyền xem Tab Kết Quả CN 2026.');
      } catch (err) {
        this.cn2026UnlockError = err.message || 'Mật khẩu không chính xác.';
      } finally {
        this.cn2026UnlockLoading = false;
      }
    },

    async lockCn2026() {
      try {
        await fetch('/api/auth/cn2026/lock', { method: 'POST' });
      } catch (_) {
        // Bỏ qua lỗi mạng khi khóa tab
      }
      this.cn2026Unlocked = false;
      this.cn2026Password = '';
      this.cn2026UnlockError = '';
      this.cn2026Data = { locked: true };
      this.destroyChart('cn2026Table1');
      this.destroyChart('cnql2026');
      this.showToast('Đã khóa quyền xem Tab Kết Quả CN 2026.');
    },

    async loadMeta() {
      try {
        const res = await fetch('/api/meta');
        if (!res.ok) throw new Error('Không thể tải siêu dữ liệu');
        const meta = await res.json();
        this.availableBranches = meta.branches || [];
        this.status = meta.status || this.status;
        this.metaDefaults = {
          date_from: meta.default_date_from,
          date_to: meta.default_date_to,
        };
        if (!this.filters.date_from) {
          this.filters.date_from = meta.default_date_from;
          this.filters.date_to = meta.default_date_to;
          this.draftFilters.date_from = meta.default_date_from;
          this.draftFilters.date_to = meta.default_date_to;
        }
      } catch (err) {
        this.showToast('Lỗi tải cấu hình ban đầu: ' + err.message, 'error');
      }
    },

    buildQueryParams() {
      const params = new URLSearchParams();
      params.set('product', this.filters.product);
      params.set('date_basis', this.filters.date_basis || 'created');
      if (this.filters.branches && this.filters.branches.length > 0) {
        params.set('branches', this.filters.branches.join(','));
      }
      if (this.filters.date_from) params.set('date_from', this.filters.date_from);
      if (this.filters.date_to) params.set('date_to', this.filters.date_to);
      return params;
    },

    async fetchDashboard() {
      this.loading = true;
      try {
        const params = this.buildQueryParams();
        const res = await fetch('/api/dashboard?' + params.toString());
        if (!res.ok) {
          const errJson = await res.json().catch(() => ({}));
          throw new Error(errJson.detail || 'Lỗi tải dữ liệu báo cáo');
        }
        const data = await res.json();
        if (!this.filters.date_from && data.date_from) {
          this.filters.date_from = data.date_from;
          this.draftFilters.date_from = data.date_from;
        }
        if (!this.filters.date_to && data.date_to) {
          this.filters.date_to = data.date_to;
          this.draftFilters.date_to = data.date_to;
        }
        this.dateColumns = data.date_columns || [];
        this.prevDateFrom = data.prev_date_from || '';
        this.prevDateTo = data.prev_date_to || '';
        this.prepaidColumns = data.prepaid_columns || [1];
        this.packageColumns = data.package_columns || [];
        this.kpi = data.kpi || this.kpi;
        this.pkdTables = data.pkd_tables || {};
        this.salemanTables = data.saleman_tables || {};
        this.cn2026Data = data.cn2026 || {};
        if (this.cn2026Data && this.cn2026Data.locked) {
          this.cn2026Unlocked = false;
          this.destroyChart('cn2026Table1');
          this.destroyChart('cnql2026');
        } else if (this.cn2026Data && (this.cn2026Data.table1 || this.cn2026Data.product)) {
          this.cn2026Unlocked = true;
        }
        const validBranchCodes = (this.cn2026Data?.table5_chart?.rows || []).map((r) => r.branch_code);
        if (this.cn2026ChartBranch !== 'ALL' && !validBranchCodes.includes(this.cn2026ChartBranch)) {
          this.cn2026ChartBranch = 'ALL';
        }
        const validT1Codes = (this.cn2026Data?.table1?.rows || []).map((r) => r.branch_code);
        if (this.cn2026Table1Branch !== 'ALL' && !validT1Codes.includes(this.cn2026Table1Branch)) {
          this.cn2026Table1Branch = 'ALL';
        }
        this.chartsData = data.charts || {};
        this.status = data.status || this.status;

        // Reset trang về 1 cho các bảng saleman khi đổi bộ lọc
        ['sm1', 'sm2', 'sm3', 'sm4', 'sm5'].forEach((k) => {
          this.tableState[k].page = 1;
        });

        this.animateKpiCounters();
        this.$nextTick(() => this.renderCharts());
      } catch (err) {
        this.showToast(err.message || 'Không thể tải báo cáo', 'error');
      } finally {
        this.loading = false;
      }
    },

    async applyFilters() {
      this.branchDropdownOpen = false;
      this.filters = {
        branches: [...this.draftFilters.branches],
        date_from: this.draftFilters.date_from,
        date_to: this.draftFilters.date_to,
        product: this.draftFilters.product,
        date_basis: this.draftFilters.date_basis || 'created',
      };
      await this.fetchDashboard();
    },

    async resetFilters() {
      this.branchDropdownOpen = false;
      this.activePreset = 'month';
      this.draftFilters = {
        branches: [],
        date_from: this.metaDefaults.date_from,
        date_to: this.metaDefaults.date_to,
        product: 'INT',
        date_basis: 'created',
      };
      this.filters = { ...this.draftFilters, branches: [] };
      Object.keys(this.tableState).forEach((k) => {
        this.tableState[k].search = '';
        this.tableState[k].page = 1;
      });
      await this.fetchDashboard();
      this.showToast('Đã đặt lại bộ lọc về mặc định.');
    },

    async refreshData() {
      this.refreshing = true;
      try {
        const res = await fetch('/api/refresh', { method: 'POST' });
        if (!res.ok) throw new Error('Làm mới dữ liệu thất bại');
        const meta = await res.json();
        this.availableBranches = meta.branches || this.availableBranches;
        this.status = meta.status || this.status;
        await this.fetchDashboard();
        this.showToast('Đã tải lại dữ liệu mới nhất từ Google Sheets!');
      } catch (err) {
        this.showToast(err.message, 'error');
      } finally {
        this.refreshing = false;
      }
    },

    // =========================================================================
    // UPLOAD & ĐỒNG BỘ DATA INT / DATA FPL (LỌC TRÙNG GIỮ MỚI NHẤT)
    // =========================================================================
    onSelectUploadFile(kind, event) {
      const file = event?.target?.files?.[0] || null;
      if (!file) return;
      this.uploadFiles[kind] = file;
    },

    onDropUploadFile(kind, event) {
      this.dragOver[kind] = false;
      const file = event?.dataTransfer?.files?.[0] || null;
      if (!file) return;
      this.uploadFiles[kind] = file;
    },

    clearUploadFile(kind) {
      this.uploadFiles[kind] = null;
      const inputId = kind === 'int' ? 'inputUploadInt' : 'inputUploadFpl';
      const el = document.getElementById(inputId);
      if (el) el.value = '';
    },

    async submitUploads() {
      if (!this.uploadFiles.int && !this.uploadFiles.fpl) {
        this.showToast('Vui lòng chọn ít nhất 1 file Data INT hoặc Data FPL.', 'error');
        return;
      }

      this.uploading = true;
      this.uploadResults = [];
      try {
        const formData = new FormData();
        if (this.uploadFiles.int) formData.append('file_int', this.uploadFiles.int);
        if (this.uploadFiles.fpl) formData.append('file_fpl', this.uploadFiles.fpl);

        const res = await fetch('/api/upload', {
          method: 'POST',
          body: formData,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || 'Upload & đồng bộ dữ liệu thất bại');
        }

        this.uploadResults = data.results || [];
        if (data.status) this.status = data.status;

        // Cập nhật lại meta (khoảng ngày mới nếu file có ngày mới hơn) rồi tải lại Dashboard
        const metaRes = await fetch('/api/meta');
        if (metaRes.ok) {
          const meta = await metaRes.json();
          this.availableBranches = meta.branches || this.availableBranches;
          this.status = meta.status || this.status;
          this.metaDefaults = {
            date_from: meta.default_date_from,
            date_to: meta.default_date_to,
          };
          if (meta.default_date_to && (!this.filters.date_to || meta.default_date_to > this.filters.date_to)) {
            this.filters.date_to = meta.default_date_to;
            this.draftFilters.date_to = meta.default_date_to;
          }
          if (meta.default_date_from && (!this.filters.date_from || meta.default_date_from < this.filters.date_from)) {
            this.filters.date_from = meta.default_date_from;
            this.draftFilters.date_from = meta.default_date_from;
          }
        }

        this.clearUploadFile('int');
        this.clearUploadFile('fpl');
        await this.fetchDashboard();

        const allSynced = this.uploadResults.every((r) => r.synced_to_sheets);
        this.showToast(
          allSynced
            ? 'Đã lọc trùng và đồng bộ trực tiếp lên Google Sheets!'
            : 'Đã lọc trùng và cập nhật dữ liệu mới nhất lên Dashboard!'
        );
      } catch (err) {
        this.showToast(err.message || 'Lỗi khi upload dữ liệu', 'error');
      } finally {
        this.uploading = false;
      }
    },

    async syncStaged(product) {
      this.uploading = true;
      try {
        const res = await fetch(`/api/upload/staged/${product}/sync`, { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || `Không thể đồng bộ Data ${product} lên Google Sheets`);
        }
        if (data.results && data.results.length) {
          this.uploadResults = data.results;
        }
        if (data.status) this.status = data.status;
        await this.fetchDashboard();
        this.showToast(`Đã đồng bộ Data ${product} trực tiếp lên Google Sheets!`);
      } catch (err) {
        this.showToast(err.message || 'Lỗi đồng bộ Google Sheets', 'error');
      } finally {
        this.uploading = false;
      }
    },

    async clearStaged(product) {
      try {
        const res = await fetch(`/api/upload/staged/${product}`, { method: 'DELETE' });
        if (!res.ok) throw new Error('Không thể xóa dữ liệu tạm');
        const meta = await res.json();
        this.availableBranches = meta.branches || this.availableBranches;
        this.status = meta.status || this.status;
        this.uploadResults = this.uploadResults.filter((r) => r.product !== product);
        await this.fetchDashboard();
        this.showToast(`Đã xóa dữ liệu tạm Data ${product} và tải lại từ Google Sheets.`);
      } catch (err) {
        this.showToast(err.message, 'error');
      }
    },

    fmtBytes(bytes) {
      const n = Number(bytes || 0);
      if (n < 1024) return n + ' B';
      if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
      return (n / (1024 * 1024)).toFixed(2) + ' MB';
    },

    // =========================================================================
    // ĐIỀU HƯỚNG TAB & PRESET THỜI GIAN
    // =========================================================================
    selectTab(tab) {
      this.activeTab = tab;
      this.sidebarOpen = false;
      this.$nextTick(() => this.renderCharts());
    },

    async selectSalemanBranch(branch) {
      this.activeTab = 'saleman';
      this.sidebarOpen = false;
      const list = branch ? [branch] : [];
      this.draftFilters.branches = [...list];
      this.filters.branches = [...list];
      await this.fetchDashboard();
    },

    applyDatePreset(presetId) {
      this.activePreset = presetId;
      const toIso = (d) => {
        const y = d.getFullYear();
        const m = String(d.getMonth() + 1).padStart(2, '0');
        const day = String(d.getDate()).padStart(2, '0');
        return `${y}-${m}-${day}`;
      };

      const now = new Date();
      let fromDate = new Date(now);
      let toDate = new Date(now);

      if (presetId === 'today') {
        // Hôm nay
      } else if (presetId === 'week') {
        const dayOfWeek = now.getDay();
        const diffToMonday = dayOfWeek === 0 ? 6 : dayOfWeek - 1;
        fromDate.setDate(now.getDate() - diffToMonday);
      } else if (presetId === 'month') {
        fromDate = new Date(now.getFullYear(), now.getMonth(), 1);
      } else if (presetId === 'prev_month') {
        fromDate = new Date(now.getFullYear(), now.getMonth() - 1, 1);
        toDate = new Date(now.getFullYear(), now.getMonth(), 0);
      }

      this.draftFilters.date_from = toIso(fromDate);
      this.draftFilters.date_to = toIso(toDate);
      this.applyFilters();
    },

    branchSelectionLabel() {
      const sel = this.draftFilters.branches || [];
      if (sel.length === 0 || sel.length === this.availableBranches.length) {
        return 'Tất cả chi nhánh (' + this.availableBranches.length + ')';
      }
      if (sel.length <= 3) return sel.join(', ');
      return `${sel.slice(0, 2).join(', ')} +${sel.length - 2} CN`;
    },

    // =========================================================================
    // XUẤT EXCEL / CSV (CHỈ DÀNH CHO ADMIN)
    // =========================================================================
    exportFile(format, tableKey) {
      if (!this.auth.is_admin) {
        this.showToast('Chỉ tài khoản Quản trị viên (Admin) mới được phép xuất dữ liệu.', 'error');
        this.openLoginModal();
        return;
      }
      const params = this.buildQueryParams();
      params.set('table', tableKey);
      const url = `/api/export/${format}?` + params.toString();
      window.location.href = url;
      this.showToast(`Đang tải file ${format.toUpperCase()}...`);
    },

    // =========================================================================
    // SẮP XẾP, TÌM KIẾM, PHÂN TRANG CHO 9 BẢNG
    // =========================================================================
    getValueByPath(obj, path) {
      if (!obj || !path) return null;
      return path.split('.').reduce((acc, part) => (acc && acc[part] !== undefined ? acc[part] : null), obj);
    },

    toggleSort(tableId, key) {
      const st = this.tableState[tableId];
      if (st.sortKey === key) {
        st.sortDir = st.sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        st.sortKey = key;
        st.sortDir = ['branch_code', 'pkd_code', 'saleman_name', 'seniority'].includes(key) ? 'asc' : 'desc';
      }
      st.page = 1;
    },

    sortIcon(tableId, key) {
      const st = this.tableState[tableId];
      if (st.sortKey !== key) return '↕';
      return st.sortDir === 'asc' ? '↑' : '↓';
    },

    getProcessedRows(tableId, rows) {
      const st = this.tableState[tableId];
      const q = (st.search || '').trim().toLowerCase();
      let list = Array.isArray(rows) ? [...rows] : [];

      if (q) {
        list = list.filter((r) => {
          const hay = [
            r.branch_code,
            r.branch_display,
            r.pkd_code,
            r.saleman_name,
            r.seniority,
            r.top_province?.name,
            ...(r.all_provinces || []).map((p) => p.name),
          ]
            .filter(Boolean)
            .join(' ')
            .toLowerCase();
          return hay.includes(q);
        });
      }

      if (st.sortKey) {
        const dir = st.sortDir === 'asc' ? 1 : -1;
        list.sort((a, b) => {
          const va = this.getValueByPath(a, st.sortKey);
          const vb = this.getValueByPath(b, st.sortKey);
          const aNull = va === null || va === undefined || va === '';
          const bNull = vb === null || vb === undefined || vb === '';
          if (aNull && bNull) return 0;
          if (aNull) return 1;
          if (bNull) return -1;
          if (typeof va === 'number' && typeof vb === 'number') {
            return (va - vb) * dir;
          }
          return String(va).localeCompare(String(vb), 'vi', { numeric: true }) * dir;
        });
      }
      return list;
    },

    // Các bảng Tab Phòng KD (1, 2, 3, 4) hỗ trợ chèn dòng tổng cộng theo từng chi nhánh
    getPkdDisplayRows(tableId, tableObj) {
      const baseRows = this.getProcessedRows(tableId, tableObj?.rows || []);
      const st = this.tableState[tableId];
      const subtotals = tableObj?.branch_subtotals || {};
      const shouldGroup =
        this.showBranchSubtotals &&
        !st.search.trim() &&
        (st.sortKey === 'branch_code' || st.sortKey === 'pkd_code');

      if (!shouldGroup) return baseRows;

      const output = [];
      for (let i = 0; i < baseRows.length; i++) {
        const current = baseRows[i];
        output.push(current);
        const next = baseRows[i + 1];
        if (!next || next.branch_code !== current.branch_code) {
          if (subtotals[current.branch_code]) {
            output.push(subtotals[current.branch_code]);
          }
        }
      }
      return output;
    },

    getPagedRows(tableId, rows) {
      const processed = this.getProcessedRows(tableId, rows);
      const st = this.tableState[tableId];
      const start = (st.page - 1) * st.pageSize;
      return processed.slice(start, start + st.pageSize);
    },

    totalPages(tableId, rows) {
      const total = this.getProcessedRows(tableId, rows).length;
      return Math.max(1, Math.ceil(total / this.tableState[tableId].pageSize));
    },

    prevPage(tableId) {
      if (this.tableState[tableId].page > 1) this.tableState[tableId].page -= 1;
    },

    nextPage(tableId, rows) {
      const maxP = this.totalPages(tableId, rows);
      if (this.tableState[tableId].page < maxP) this.tableState[tableId].page += 1;
    },

    paginationSummary(tableId, rows) {
      const total = this.getProcessedRows(tableId, rows).length;
      if (total === 0) return 'Không có bản ghi nào';
      const st = this.tableState[tableId];
      const from = (st.page - 1) * st.pageSize + 1;
      const to = Math.min(total, st.page * st.pageSize);
      return `Hiển thị ${from}–${to} trong tổng số ${total} bản ghi`;
    },

    toggleProvinceExpand(key) {
      this.expandedProvinces[key] = !this.expandedProvinces[key];
    },

    // =========================================================================
    // HIỆU ỨNG ACETERNITY UI (Spotlight & KPI Counter Animation)
    // =========================================================================
    trackSpotlight(event) {
      const card = event.currentTarget;
      const rect = card.getBoundingClientRect();
      card.style.setProperty('--mouse-x', `${event.clientX - rect.left}px`);
      card.style.setProperty('--mouse-y', `${event.clientY - rect.top}px`);
    },

    animateKpiCounters() {
      const keys = [
        'total_pttb',
        'total_plan',
        'completion_rate',
        'online_count',
        'normal_count',
        'terminated_count',
        'hcm_total',
      ];
      const startVals = {};
      const endVals = {};
      keys.forEach((k) => {
        startVals[k] = Number(this.animatedKpi[k] || 0);
        endVals[k] = Number(this.kpi[k] || 0);
      });

      const duration = 520;
      const startTime = performance.now();

      const step = (now) => {
        const progress = Math.min(1, (now - startTime) / duration);
        const eased = 1 - Math.pow(1 - progress, 3);
        keys.forEach((k) => {
          const val = startVals[k] + (endVals[k] - startVals[k]) * eased;
          this.animatedKpi[k] = k === 'completion_rate' ? Number(val.toFixed(1)) : Math.round(val);
        });
        if (progress < 1) {
          requestAnimationFrame(step);
        }
      };
      requestAnimationFrame(step);
    },

    showToast(message, type = 'info') {
      if (this.toast.timer) clearTimeout(this.toast.timer);
      this.toast.message = message;
      this.toast.type = type;
      this.toast.visible = true;
      this.toast.timer = setTimeout(() => {
        this.toast.visible = false;
      }, 3200);
    },

    // =========================================================================
    // BIỂU ĐỒ CHART.JS
    // =========================================================================
    destroyChart(id) {
      if (_chartInstances[id]) {
        _chartInstances[id].destroy();
        delete _chartInstances[id];
      }
    },

    renderCharts() {
      if (typeof Chart === 'undefined') return;
      Chart.defaults.font.family = '"Be Vietnam Pro", system-ui, sans-serif';
      Chart.defaults.color = '#475569';

      const draw = () => {
        if (this.activeTab === 'pkd') {
          this.renderDailyLineChart();
          this.renderHcmProvinceChart();
          this.renderCustomerTypeChart();
        } else if (this.activeTab === 'saleman') {
          this.renderTopSalemenChart();
        } else if (this.activeTab === 'cn2026' && this.cn2026Unlocked) {
          this.renderCn2026Table1LineChart();
          this.renderCnqlChart();
        }
      };

      draw();
      // Đảm bảo Chart.js tính đúng kích thước sau khi Alpine x-transition & x-if hoàn tất
      setTimeout(() => {
        if (this.activeTab === 'cn2026' && this.cn2026Unlocked && !_chartInstances.cn2026Table1) {
          this.renderCn2026Table1LineChart();
        }
        if (this.activeTab === 'cn2026' && this.cn2026Unlocked && this.filters.product !== 'FPL' && !_chartInstances.cnql2026) {
          this.renderCnqlChart();
        }
        Object.values(_chartInstances).forEach((inst) => {
          if (inst && typeof inst.resize === 'function') inst.resize();
        });
      }, 140);
    },

    renderDailyLineChart() {
      const ctx = document.getElementById('chartDailyLine');
      if (!ctx || !this.chartsData.daily_line) return;
      this.destroyChart('dailyLine');
      const d = this.chartsData.daily_line;
      const labels = Array.from(d.labels || []);
      _chartInstances.dailyLine = new Chart(ctx, {
        type: 'line',
        data: {
          labels,
          datasets: [
            {
              label: 'Tổng PTTB',
              data: Array.from(d.pttb || []),
              borderColor: '#0F2A5F',
              backgroundColor: 'rgba(29, 78, 216, 0.12)',
              fill: true,
              tension: 0.3,
              borderWidth: 2.5,
              pointRadius: 5,
              pointHoverRadius: 7,
              pointBackgroundColor: '#0F2A5F',
            },
            {
              label: 'HĐ bình thường',
              data: Array.from(d.normal || []),
              borderColor: '#16A34A',
              backgroundColor: 'transparent',
              tension: 0.3,
              borderWidth: 2.2,
              pointRadius: 4,
              pointHoverRadius: 6,
              pointBackgroundColor: '#16A34A',
            },
            {
              label: 'HĐ đã online',
              data: Array.from(d.online || []),
              borderColor: '#F97316',
              borderDash: [4, 4],
              backgroundColor: 'transparent',
              tension: 0.3,
              borderWidth: 2.2,
              pointRadius: 4,
              pointHoverRadius: 6,
              pointBackgroundColor: '#F97316',
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } } },
          scales: {
            y: { beginAtZero: true, grid: { color: '#f1f5f9' } },
            x: { grid: { display: false } },
          },
        },
      });
    },

    renderHcmProvinceChart() {
      const ctx = document.getElementById('chartHcmProvince');
      if (!ctx || !this.chartsData.hcm_province_pie) return;
      this.destroyChart('hcmPie');
      const d = this.chartsData.hcm_province_pie;
      const labels = Array.from(d.labels || []);
      const values = Array.from(d.values || []).map((v) => Number(v || 0));
      const total = values.reduce((a, b) => a + b, 0);
      _chartInstances.hcmPie = new Chart(ctx, {
        type: 'pie',
        data: {
          labels: labels.map((lbl, idx) => {
            const pct = total > 0 ? ((values[idx] / total) * 100).toFixed(1) : '0.0';
            return `${lbl}: ${values[idx].toLocaleString('vi-VN')} (${pct}%)`;
          }),
          datasets: [
            {
              data: values,
              backgroundColor: ['#0F2A5F', '#F97316'],
              hoverOffset: 8,
              borderWidth: 2,
              borderColor: '#FFFFFF',
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } },
            tooltip: {
              callbacks: {
                label: (item) => {
                  const val = Number(item.raw || 0);
                  const pct = total > 0 ? ((val / total) * 100).toFixed(1) : '0.0';
                  return `${labels[item.dataIndex]}: ${val.toLocaleString('vi-VN')} HĐ (${pct}%)`;
                },
              },
            },
          },
        },
      });
    },

    renderCustomerTypeChart() {
      const ctx = document.getElementById('chartCustomerType');
      const d = this.chartsData.customer_type_pie;
      if (!ctx || !d) return;
      this.destroyChart('customerTypePie');
      const labels = Array.from(d.labels || []);
      const values = Array.from(d.values || []).map((v) => Number(v || 0));
      const total = values.reduce((a, b) => a + b, 0);
      const palette = [
        '#0F2A5F', '#0284C7', '#16A34A', '#F97316',
        '#9333EA', '#E11D48', '#0D9488', '#CA8A04',
        '#4F46E5', '#DB2777', '#059669', '#64748B',
      ];
      _chartInstances.customerTypePie = new Chart(ctx, {
        type: 'pie',
        data: {
          labels: labels.map((lbl, idx) => {
            const pct = total > 0 ? ((values[idx] / total) * 100).toFixed(1) : '0.0';
            return `${lbl}: ${values[idx].toLocaleString('vi-VN')} (${pct}%)`;
          }),
          datasets: [
            {
              data: values,
              backgroundColor: labels.map((_, i) => palette[i % palette.length]),
              hoverOffset: 8,
              borderWidth: 2,
              borderColor: '#FFFFFF',
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 10, padding: 8, font: { size: 10 } } },
            tooltip: {
              callbacks: {
                label: (item) => {
                  const val = Number(item.raw || 0);
                  const pct = total > 0 ? ((val / total) * 100).toFixed(1) : '0.0';
                  return `${labels[item.dataIndex]}: ${val.toLocaleString('vi-VN')} HĐ (${pct}%)`;
                },
              },
            },
          },
        },
      });
    },

    renderTopSalemenChart() {
      const ctx = document.getElementById('chartTopSalemen');
      if (!ctx || !this.chartsData.top_salemen_bar) return;
      this.destroyChart('topSalemen');
      const d = this.chartsData.top_salemen_bar;
      const pttbValues = Array.from(d.pttb || []).map((v) => Number(v || 0));

      // Plugin vẽ trực tiếp số Tổng PTTB ở đầu cột xanh đậm của từng Saleman
      const pttbValueLabelPlugin = {
        id: 'topSalemenPttbLabels',
        afterDatasetsDraw(chart) {
          const meta = chart.getDatasetMeta(0);
          if (!meta || meta.hidden) return;
          const { ctx: c } = chart;
          c.save();
          c.font = '700 11px "Be Vietnam Pro", system-ui, sans-serif';
          c.textAlign = 'left';
          c.textBaseline = 'middle';
          meta.data.forEach((bar, idx) => {
            const val = pttbValues[idx];
            if (val === undefined || val === null) return;
            const text = `${val.toLocaleString('vi-VN')} HĐ`;
            const x = bar.x + 6;
            const y = bar.y;
            c.lineWidth = 3;
            c.strokeStyle = 'rgba(255, 255, 255, 0.92)';
            c.strokeText(text, x, y);
            c.fillStyle = '#0F2A5F';
            c.fillText(text, x, y);
          });
          c.restore();
        },
      };

      _chartInstances.topSalemen = new Chart(ctx, {
        type: 'bar',
        data: {
          labels: Array.from(d.labels || []),
          datasets: [
            {
              label: 'Tổng PTTB',
              data: pttbValues,
              backgroundColor: 'rgba(15, 42, 95, 0.88)',
              borderRadius: 6,
            },
            {
              label: 'HĐ bình thường',
              data: Array.from(d.normal || []),
              backgroundColor: 'rgba(22, 163, 74, 0.85)',
              borderRadius: 6,
            },
            {
              label: 'Kế hoạch',
              data: Array.from(d.plan || []),
              backgroundColor: 'rgba(249, 115, 22, 0.38)',
              borderColor: '#EA580C',
              borderWidth: 1.5,
              borderRadius: 6,
            },
          ],
        },
        plugins: [pttbValueLabelPlugin],
        options: {
          indexAxis: 'y',
          responsive: true,
          maintainAspectRatio: false,
          layout: { padding: { right: 52 } },
          plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } } },
          scales: {
            x: { beginAtZero: true, grace: '8%', grid: { color: '#f1f5f9' } },
            y: { grid: { display: false }, ticks: { font: { size: 11 } } },
          },
        },
      });
    },

    setCn2026Table1Branch(branchCode) {
      this.cn2026Table1Branch = branchCode || 'ALL';
      this.$nextTick(() => this.renderCn2026Table1LineChart());
    },

    getCn2026Table1BranchOptions() {
      const rows = this.cn2026Data?.table1?.rows || [];
      return [...rows].sort((a, b) =>
        String(a.branch_display || a.branch_code).localeCompare(
          String(b.branch_display || b.branch_code),
          'vi',
          { numeric: true }
        )
      );
    },

    renderCn2026Table1LineChart() {
      const t1 = this.cn2026Data?.table1;
      if (!t1) {
        this.destroyChart('cn2026Table1');
        return;
      }
      const ctx = document.getElementById('chartCn2026Table1');
      if (!ctx) {
        // Chờ Alpine hoàn tất render <template x-if> lần đầu nếu canvas chưa kịp gắn vào DOM
        if (this.activeTab === 'cn2026') {
          requestAnimationFrame(() => {
            const retryCtx = document.getElementById('chartCn2026Table1');
            if (retryCtx) this.renderCn2026Table1LineChart();
          });
        }
        return;
      }
      this.destroyChart('cn2026Table1');

      const ytdMonth = Number(t1.ytd_month || 0);
      const months = [];
      for (let m = 1; m <= ytdMonth; m++) months.push('T' + m);
      const labels = months.map((m) => 'Tháng ' + m.slice(1));
      const allBranches = this.getCn2026Table1BranchOptions();
      const branchKey = this.cn2026Table1Branch || 'ALL';
      const selectedBranch = branchKey === 'ALL' ? null : allBranches.find((r) => r.branch_code === branchKey);

      const palette = [
        '#0F2A5F', '#0284C7', '#16A34A', '#EA580C',
        '#9333EA', '#E11D48', '#0D9488', '#CA8A04',
        '#4F46E5', '#DB2777', '#059669', '#64748B',
      ];

      let datasets = [];
      if (selectedBranch) {
        datasets = [
          {
            label: `${selectedBranch.branch_display} – Thực hiện`,
            data: months.map((mk) => selectedBranch.months?.[mk]?.actual ?? null),
            borderColor: '#0F2A5F',
            backgroundColor: 'rgba(15, 42, 95, 0.08)',
            fill: true,
            tension: 0.25,
            borderWidth: 2.8,
            pointRadius: 4.5,
            pointHoverRadius: 7,
            pointBackgroundColor: '#0F2A5F',
            pointBorderColor: '#FFFFFF',
            pointBorderWidth: 1.5,
          },
          {
            label: `${selectedBranch.branch_display} – Kế hoạch`,
            data: months.map((mk) => selectedBranch.months?.[mk]?.plan ?? null),
            borderColor: '#EA580C',
            backgroundColor: 'transparent',
            borderDash: [6, 4],
            fill: false,
            tension: 0.2,
            borderWidth: 2,
            pointRadius: 3.5,
            pointHoverRadius: 6,
            pointBackgroundColor: '#EA580C',
            pointBorderColor: '#FFFFFF',
            pointBorderWidth: 1.5,
          },
        ];
      } else {
        datasets = allBranches.map((row, idx) => {
          const col = palette[idx % palette.length];
          return {
            label: row.branch_display,
            data: months.map((mk) => row.months?.[mk]?.actual ?? null),
            borderColor: col,
            backgroundColor: 'transparent',
            fill: false,
            tension: 0.25,
            borderWidth: 2.2,
            pointRadius: 3.5,
            pointHoverRadius: 6,
            pointBackgroundColor: col,
            pointBorderColor: '#FFFFFF',
            pointBorderWidth: 1.2,
          };
        });
      }

      const valueLabelPlugin = {
        id: 'cn2026Table1Labels',
        afterDatasetsDraw(chart) {
          const { ctx: c, chartArea } = chart;
          const visibleIndices = chart.data.datasets
            .map((_, i) => i)
            .filter((i) => !chart.getDatasetMeta(i).hidden);
          if (visibleIndices.length === 0) return;

          c.save();
          c.font = '700 10px "Be Vietnam Pro", system-ui, sans-serif';
          c.textBaseline = 'middle';

          if (visibleIndices.length <= 3) {
            // Hiển thị đầy đủ giá trị tại từng tháng với khoảng cách tự né đè chữ
            c.textAlign = 'center';
            const pointCount = chart.data.labels?.length || 0;
            for (let idx = 0; idx < pointCount; idx++) {
              const items = [];
              visibleIndices.forEach((dsIdx) => {
                const ds = chart.data.datasets[dsIdx];
                const pt = chart.getDatasetMeta(dsIdx).data[idx];
                const val = ds.data?.[idx];
                if (!pt || val === undefined || val === null) return;
                items.push({
                  color: ds.borderColor || '#0F2A5F',
                  text: Number(val).toLocaleString('vi-VN'),
                  x: pt.x,
                  yPoint: pt.y,
                  yText: pt.y - 11,
                });
              });
              items.sort((a, b) => a.yPoint - b.yPoint);
              for (let i = 1; i < items.length; i++) {
                if (items[i].yText - items[i - 1].yText < 14) {
                  items[i].yText = Math.max(items[i].yPoint + 12, items[i - 1].yText + 14);
                }
              }
              items.forEach((item) => {
                const yClamped = Math.max(chartArea.top + 8, Math.min(chartArea.bottom - 8, item.yText));
                c.lineWidth = 3.5;
                c.strokeStyle = 'rgba(255, 255, 255, 0.95)';
                c.strokeText(item.text, item.x, yClamped);
                c.fillStyle = item.color;
                c.fillText(item.text, item.x, yClamped);
              });
            }
          } else {
            // Khi xem tất cả 12 chi nhánh: hiển thị nhãn tên CN + số tại tháng mới nhất ở lề phải
            c.textAlign = 'left';
            const lastIdx = (chart.data.labels?.length || 1) - 1;
            const endItems = [];
            visibleIndices.forEach((dsIdx) => {
              const ds = chart.data.datasets[dsIdx];
              const pt = chart.getDatasetMeta(dsIdx).data[lastIdx];
              const val = ds.data?.[lastIdx];
              if (!pt || val === undefined || val === null) return;
              endItems.push({
                color: ds.borderColor || '#0F2A5F',
                text: `${ds.label}: ${Number(val).toLocaleString('vi-VN')}`,
                x: pt.x + 8,
                yText: pt.y,
              });
            });
            endItems.sort((a, b) => a.yText - b.yText);
            for (let i = 1; i < endItems.length; i++) {
              if (endItems[i].yText - endItems[i - 1].yText < 13) {
                endItems[i].yText = endItems[i - 1].yText + 13;
              }
            }
            endItems.forEach((item) => {
              const yClamped = Math.max(chartArea.top + 7, Math.min(chartArea.bottom - 7, item.yText));
              c.lineWidth = 3;
              c.strokeStyle = 'rgba(255, 255, 255, 0.95)';
              c.strokeText(item.text, item.x, yClamped);
              c.fillStyle = item.color;
              c.fillText(item.text, item.x, yClamped);
            });
          }
          c.restore();
        },
      };

      _chartInstances.cn2026Table1 = new Chart(ctx, {
        type: 'line',
        data: { labels, datasets },
        plugins: [valueLabelPlugin],
        options: {
          responsive: true,
          maintainAspectRatio: false,
          layout: {
            padding: {
              top: 22,
              right: selectedBranch ? 24 : 96,
              left: 8,
            },
          },
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: {
              position: 'bottom',
              labels: { boxWidth: 12, usePointStyle: true, font: { size: 11 } },
            },
            tooltip: {
              itemSort: (a, b) => Number(b.raw || 0) - Number(a.raw || 0),
              callbacks: {
                label: (item) => `${item.dataset.label}: ${Number(item.raw || 0).toLocaleString('vi-VN')}`,
              },
            },
          },
          scales: {
            x: { grid: { color: '#f8fafc' }, ticks: { font: { size: 11, weight: '600' } } },
            y: {
              beginAtZero: true,
              grace: '12%',
              grid: { color: '#f1f5f9' },
              ticks: { callback: (v) => Number(v).toLocaleString('vi-VN') },
            },
          },
        },
      });
    },

    setCn2026ChartBranch(branchCode) {
      this.cn2026ChartBranch = branchCode || 'ALL';
      this.$nextTick(() => this.renderCnqlChart());
    },

    getCnqlBranchOptions() {
      const rows = this.cn2026Data?.table5_chart?.rows || [];
      return [...rows].sort((a, b) =>
        String(a.branch_display || a.branch_code).localeCompare(
          String(b.branch_display || b.branch_code),
          'vi',
          { numeric: true }
        )
      );
    },

    getCnqlMonthlySeries() {
      const chartData = this.cn2026Data?.table5_chart;
      if (!chartData) {
        return {
          months: [],
          gross_internet: [],
          gross_fpt_play: [],
          camera: [],
          totals: { gross_internet: 0, gross_fpt_play: 0, camera: 0 },
          scopeLabel: 'Tất cả chi nhánh (HCM)',
        };
      }
      const ytdMonth = Number(chartData.ytd_month || 0);
      const months = [];
      for (let m = 1; m <= ytdMonth; m++) {
        months.push('T' + m);
      }
      const rows = chartData.rows || [];
      const branchKey = this.cn2026ChartBranch || 'ALL';
      const selectedRow = branchKey === 'ALL' ? null : rows.find((r) => r.branch_code === branchKey);
      const sourceRows = selectedRow ? [selectedRow] : rows;

      const gross_internet = [];
      const gross_fpt_play = [];
      const camera = [];
      months.forEach((mk) => {
        let si = 0;
        let sf = 0;
        let sc = 0;
        sourceRows.forEach((r) => {
          si += Number(r.by_month?.[mk]?.gross_internet || 0);
          sf += Number(r.by_month?.[mk]?.gross_fpt_play || 0);
          sc += Number(r.by_month?.[mk]?.camera || 0);
        });
        gross_internet.push(si);
        gross_fpt_play.push(sf);
        camera.push(sc);
      });

      const sumArr = (arr) => arr.reduce((a, b) => a + b, 0);
      return {
        months,
        gross_internet,
        gross_fpt_play,
        camera,
        totals: {
          gross_internet: sumArr(gross_internet),
          gross_fpt_play: sumArr(gross_fpt_play),
          camera: sumArr(camera),
        },
        scopeLabel: selectedRow
          ? `${selectedRow.branch_display} (${selectedRow.branch_code})`
          : 'Tất cả chi nhánh (HCM)',
      };
    },

    renderCnqlChart() {
      this.destroyChart('cnql2026');
      if (this.filters.product === 'FPL') return;
      const ctx = document.getElementById('chartCnql2026');
      const chartData = this.cn2026Data?.table5_chart;
      if (!ctx || !chartData) return;

      const series = this.getCnqlMonthlySeries();
      const labels = series.months.map((m) => 'Tháng ' + m.slice(1));
      const intValues = series.gross_internet;
      const fplValues = series.gross_fpt_play;
      const camValues = series.camera;

      // Plugin vẽ giá trị trực tiếp tại từng điểm theo tháng, tự né đè chữ khi 2 đường gần nhau
      const cnqlLineValueLabelPlugin = {
        id: 'cnqlLineValueLabels',
        afterDatasetsDraw(chart) {
          const { ctx: c, chartArea } = chart;
          const colors = ['#0F2A5F', '#0369A1', '#C2410C'];
          c.save();
          c.font = '700 10px "Be Vietnam Pro", system-ui, sans-serif';
          c.textAlign = 'center';
          c.textBaseline = 'middle';

          const pointCount = chart.data.labels?.length || 0;
          for (let idx = 0; idx < pointCount; idx++) {
            const items = [];
            chart.data.datasets.forEach((ds, dsIdx) => {
              const meta = chart.getDatasetMeta(dsIdx);
              if (!meta || meta.hidden) return;
              const pt = meta.data[idx];
              const val = ds.data?.[idx];
              if (!pt || val === undefined || val === null) return;
              items.push({
                color: colors[dsIdx] || '#0F2A5F',
                text: Number(val).toLocaleString('vi-VN'),
                x: pt.x,
                yPoint: pt.y,
                yText: pt.y - 11,
              });
            });

            items.sort((a, b) => a.yPoint - b.yPoint);
            for (let i = 1; i < items.length; i++) {
              if (items[i].yText - items[i - 1].yText < 14) {
                items[i].yText = Math.max(items[i].yPoint + 12, items[i - 1].yText + 14);
              }
            }

            items.forEach((item) => {
              const yClamped = Math.max(chartArea.top + 8, Math.min(chartArea.bottom - 8, item.yText));
              c.lineWidth = 3.5;
              c.strokeStyle = 'rgba(255, 255, 255, 0.95)';
              c.strokeText(item.text, item.x, yClamped);
              c.fillStyle = item.color;
              c.fillText(item.text, item.x, yClamped);
            });
          }
          c.restore();
        },
      };

      _chartInstances.cnql2026 = new Chart(ctx, {
        type: 'line',
        data: {
          labels,
          datasets: [
            {
              label: 'Gross Internet CNQL',
              data: intValues,
              borderColor: '#0F2A5F',
              backgroundColor: 'rgba(15, 42, 95, 0.08)',
              fill: true,
              tension: 0.25,
              borderWidth: 2.5,
              pointRadius: 4.5,
              pointHoverRadius: 6.5,
              pointBackgroundColor: '#0F2A5F',
              pointBorderColor: '#FFFFFF',
              pointBorderWidth: 1.5,
            },
            {
              label: 'Gross FPT Play theo HĐ CNQL',
              data: fplValues,
              borderColor: '#0284C7',
              backgroundColor: 'rgba(2, 132, 199, 0.08)',
              fill: false,
              tension: 0.25,
              borderWidth: 2.5,
              pointRadius: 4.5,
              pointHoverRadius: 6.5,
              pointBackgroundColor: '#0284C7',
              pointBorderColor: '#FFFFFF',
              pointBorderWidth: 1.5,
            },
            {
              label: 'Camera (thiết bị) CNQL',
              data: camValues,
              borderColor: '#EA580C',
              backgroundColor: 'rgba(234, 88, 12, 0.08)',
              fill: false,
              tension: 0.25,
              borderWidth: 2.5,
              pointRadius: 4.5,
              pointHoverRadius: 6.5,
              pointBackgroundColor: '#EA580C',
              pointBorderColor: '#FFFFFF',
              pointBorderWidth: 1.5,
            },
          ],
        },
        plugins: [cnqlLineValueLabelPlugin],
        options: {
          responsive: true,
          maintainAspectRatio: false,
          layout: { padding: { top: 26, right: 24, left: 10 } },
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 14, usePointStyle: true, font: { size: 11 } } },
            tooltip: {
              callbacks: {
                label: (item) => `${item.dataset.label}: ${Number(item.raw || 0).toLocaleString('vi-VN')}`,
              },
            },
          },
          scales: {
            x: { grid: { color: '#f8fafc' }, ticks: { font: { size: 11, weight: '600' } } },
            y: {
              beginAtZero: true,
              grace: '14%',
              grid: { color: '#f1f5f9' },
              ticks: { callback: (v) => Number(v).toLocaleString('vi-VN') },
            },
          },
        },
      });
    },

    // =========================================================================
    // ĐỊNH DẠNG SỐ, NGÀY, TIỀN VNĐ & MÀU PROGRESS BAR
    // =========================================================================
    fmtInt(val) {
      const num = Number(val || 0);
      return num.toLocaleString('vi-VN');
    },

    fmtVnd(val) {
      const num = Math.round(Number(val || 0));
      return num.toLocaleString('vi-VN') + ' ₫';
    },

    fmtPct(val) {
      const num = Number(val || 0);
      return num.toFixed(1) + '%';
    },

    fmtSignedInt(val) {
      const num = Math.round(Number(val || 0));
      if (num > 0) return '+' + num.toLocaleString('vi-VN');
      return num.toLocaleString('vi-VN');
    },

    fmtSignedPct(val) {
      if (val === null || val === undefined) return '—';
      const num = Number(val);
      if (Number.isNaN(num)) return '—';
      const prefix = num > 0 ? '+' : '';
      return `${prefix}${num.toFixed(1)}%`;
    },

    fmtMomPctOrNew(pct, curr, prev) {
      if (pct !== null && pct !== undefined && !Number.isNaN(Number(pct))) {
        const num = Number(pct);
        return `${num > 0 ? '+' : ''}${num.toFixed(1)}%`;
      }
      if (Number(curr || 0) > 0 && Number(prev || 0) <= 0) {
        return 'Mới';
      }
      return '—';
    },

    momBadgeClass(diff, invertGood = false) {
      if (diff === null || diff === undefined) {
        return 'bg-slate-100 text-slate-500';
      }
      const num = Number(diff);
      if (Number.isNaN(num) || num === 0) {
        return 'bg-slate-100 text-slate-600';
      }
      const isGood = invertGood ? num < 0 : num > 0;
      return isGood ? 'bg-positive-100 text-positive-700' : 'bg-rose-100 text-rose-600';
    },

    momTextClass(diff, invertGood = false) {
      if (diff === null || diff === undefined) return 'text-slate-500';
      const num = Number(diff);
      if (Number.isNaN(num) || num === 0) return 'text-slate-600';
      const isGood = invertGood ? num < 0 : num > 0;
      return isGood ? 'text-positive-700' : 'text-rose-600';
    },

    prevPeriodShort() {
      if (!this.prevDateFrom || !this.prevDateTo) return '';
      return `${this.fmtDateShort(this.prevDateFrom)}–${this.fmtDateShort(this.prevDateTo)}`;
    },

    fmtDateShort(iso) {
      if (!iso || iso.length < 10) return iso || '';
      return `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
    },

    fmtDateVN(iso) {
      if (!iso || iso.length < 10) return '—';
      return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
    },

    formatDateTime(isoStr) {
      if (!isoStr) return '—';
      const d = new Date(isoStr);
      if (isNaN(d.getTime())) return '—';
      return d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    },

    // Quy tắc màu tỉ lệ hoàn thành: xanh lá ≥100%, cam 70–99%, đỏ nhạt <70%
    rateBarClass(rate) {
      const r = Number(rate || 0);
      if (r >= 100) return 'bg-positive-500';
      if (r >= 70) return 'bg-accent-500';
      return 'bg-rose-400';
    },

    rateBadgeClass(rate) {
      const r = Number(rate || 0);
      if (r >= 100) return 'bg-positive-100 text-positive-700';
      if (r >= 70) return 'bg-accent-100 text-accent-700';
      return 'bg-rose-100 text-rose-600';
    },

    rateTextClass(rate) {
      const r = Number(rate || 0);
      if (r >= 100) return 'text-positive-700';
      if (r >= 70) return 'text-accent-600';
      return 'text-rose-500';
    },

    fmtOptionalPct(val) {
      if (val === null || val === undefined || val === '') return '—';
      const num = Number(val);
      if (Number.isNaN(num)) return '—';
      return num.toFixed(1) + '%';
    },

    // Quy tắc màu Tab Kết Quả CN 2026:
    // - Bảng 1, 3, 4: >=100% xanh lá, <100% đỏ
    // - Bảng 2 (Rời mạng CNQL): >=100% đỏ, <100% xanh lá
    cn2026RateBadgeClass(rate, isInverse = false) {
      if (rate === null || rate === undefined || rate === '') {
        return 'bg-slate-100 text-slate-400';
      }
      const r = Number(rate);
      if (Number.isNaN(r)) return 'bg-slate-100 text-slate-400';
      const isGood = isInverse ? r < 100 : r >= 100;
      return isGood ? 'bg-positive-100 text-positive-700' : 'bg-rose-100 text-rose-600';
    },

    cn2026RateBarClass(rate, isInverse = false) {
      if (rate === null || rate === undefined || rate === '') return 'bg-slate-200';
      const r = Number(rate);
      if (Number.isNaN(r)) return 'bg-slate-200';
      const isGood = isInverse ? r < 100 : r >= 100;
      return isGood ? 'bg-positive-500' : 'bg-rose-500';
    },

    cn2026RateTextClass(rate, isInverse = false) {
      if (rate === null || rate === undefined || rate === '') return 'text-slate-400';
      const r = Number(rate);
      if (Number.isNaN(r)) return 'text-slate-400';
      const isGood = isInverse ? r < 100 : r >= 100;
      return isGood ? 'text-positive-700' : 'text-rose-600';
    },
  };
}
