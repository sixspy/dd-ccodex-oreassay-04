window.OARejects = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", loading: false, filter: "", dossier: null, dErr: "" }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try { this.rows = await OAApi.rejects(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    async openDossier(row) {
      try { this.dossier = await OAApi.rejectDossier(row.code); this.dErr = ""; }
      catch (e) { this.dErr = e.message; }
    },
    fmtTs(ts) { if (!ts) return "—"; return new Date(ts * 1000).toLocaleString("zh-CN"); },
    rowClass(row) {
      const s = row.status;
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    }
  },
  template: `
  <div class="view-rejects">
    <div class="view-head">
      <h2 class="section-title">退样复检台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>复检号</th><th>样号</th><th>原因</th><th>状态</th><th>作废原证</th><th>卷宗</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.sample_code }}</td><td>{{ row.reason }}</td><td>{{ row.status }}</td>
            <td>{{ row.voided_cert_code || '—' }}</td>
            <td><button type="button" class="btn ghost" @click="openDossier(row)">调卷</button></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/rejects</p>
    </div>
    <div class="panel" v-if="dossier">
      <h3>退样卷宗 · {{ dossier.reject.code }}</h3>
      <div class="msg err" v-if="dErr">{{ dErr }}</div>
      <p class="muted">
        复检单 {{ dossier.reject.code }} ↔ 原正式证
        {{ dossier.original_cert ? dossier.original_cert.code + '（' + dossier.original_cert.status + '）' : '无' }}
        ，同卷勾销。
      </p>
      <p class="muted" v-if="dossier.original_cert && dossier.original_cert.note">{{ dossier.original_cert.note }}</p>
      <table class="data-table">
        <thead><tr><th>字段</th><th>旧值</th><th>新值</th><th>操作者</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="c in dossier.cert_changes" :key="'dc'+c.id">
            <td>{{ c.field_name }}</td><td>{{ c.old_value }}</td><td>{{ c.new_value }}</td>
            <td>{{ c.actor }}</td><td>{{ fmtTs(c.created_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>退样复检须作废原正式品位证：复检单与证册作废栏同事务勾销，未废证整笔回滚。</p>
      <p>作废须写复检号与原证号；退样厅只核作废戳与复检号。</p>
    </section>
  </div>`
};
