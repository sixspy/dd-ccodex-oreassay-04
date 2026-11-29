window.OADashboard = {
  props: ["refreshKey"],
  data() { return { d: null, err: "" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try { this.d = await OAApi.dashboard(); this.err = ""; }
      catch (e) { this.err = e.message; }
    },
    readyClass(row) { return row.ready ? "row-ok" : "row-warn"; }
  },
  template: `
  <div class="view-dashboard">
    <h2 class="section-title">化验交割总览</h2>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="grid-cards" v-if="d">
      <div class="stat" v-for="(v,k) in statMap" :key="k"><div class="k">{{ k }}</div><div class="v">{{ v }}</div></div>
    </div>
    <div class="panel" v-if="d">
      <h3>矿批齐套（以有效正式证为准）</h3>
      <p class="muted" v-if="d.voided_grade_certs">已作废正式证 {{ d.voided_grade_certs }} 张，不计入齐套。</p>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>矿批</th><th>状态</th><th>有效正式证</th><th>已退样样</th><th>齐套</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="row in d.lot_readiness" :key="row.lot_id" :class="readyClass(row)">
              <td>{{ row.lot_code }}</td>
              <td>{{ row.lot_status }}</td>
              <td>{{ row.official_active }}</td>
              <td>{{ row.rejected_samples }}</td>
              <td>{{ row.ready ? '齐套' : '缺证' }}</td>
              <td>{{ row.reason || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="panel" v-if="d">
      <h3>业务骨架</h3>
      <p>{{ d.skeleton }}</p>
      <h3>H3 备择写路径</h3>
      <ul><li v-for="(h,i) in d.h3_candidates" :key="i">{{ h }}</li></ul>
      <h3>矿批状态分布</h3>
      <div class="grid-cards">
        <div class="stat" v-for="(v,k) in d.lots_by_status" :key="k">
          <div class="k">{{ k }}</div><div class="v">{{ v }}</div>
        </div>
      </div>
    </div>
  </div>`,
  computed: {
    statMap() {
      if (!this.d) return {};
      const d = this.d;
      return {
        "矿山": d.mines,
        "矿批": d.ore_lots,
        "已封样": d.samples_sealed,
        "待封样": d.samples_draft,
        "有效正式证": d.official_grade_certs,
        "已作废证": d.voided_grade_certs,
        "扣湿锁定": d.moisture_locked,
        "交割回写": d.settle_posted,
        "发运放行": d.ship_released,
        "在检批次": d.assay_running,
        "开放退样": d.open_rejects,
        "化验台": d.lab_benches,
      };
    },
  },
};
