import { api } from "../api.js";
const { ref, onMounted, defineComponent } = Vue;
export function createCartLoad() {
  return defineComponent({
    name: "CartLoad",
    setup() {
      const items = ref([]);
      const form = ref({ code: "", shelf_tiers: 6 });
      const confirmForm = ref({
        cart_id: 1, glaze_batch_id: 1, firing_id: 1,
        sagger_code: "SG-方12", tier: 1, piece_count: 4,
        lock_key: "釉料装窑互斥",
      });
      const readiness = ref(null);
      const confirmResult = ref(null);
      const msg = ref("");
      async function load() { items.value = (await api("/api/carts")).items || []; }
      async function create() { await api("/api/carts", { method: "POST", body: form.value }); await load(); }
      async function occupy(id) { await api(`/api/carts/${id}/occupy`, { method: "POST", body: {} }); await load(); }
      async function release(id) { await api(`/api/carts/${id}/release`, { method: "POST", body: {} }); await load(); }

      async function checkReadiness() {
        msg.value = "";
        confirmResult.value = null;
        try {
          readiness.value = await api(
            `/api/carts/${confirmForm.value.cart_id}/load-readiness?glaze_batch_id=${confirmForm.value.glaze_batch_id}&firing_id=${confirmForm.value.firing_id}`
          );
        } catch (e) { readiness.value = null; msg.value = e.message; }
      }

      async function acquireLock() {
        msg.value = "";
        try {
          await api("/api/locks/acquire", {
            method: "POST",
            body: { lock_key: confirmForm.value.lock_key, ttl_seconds: 180 },
          });
        } catch (e) { msg.value = e.message; }
      }

      async function confirmLoad() {
        msg.value = "";
        confirmResult.value = null;
        const body = {
          glaze_batch_id: confirmForm.value.glaze_batch_id,
          firing_id: confirmForm.value.firing_id,
          lock_key: confirmForm.value.lock_key,
          mode: "formal",
          rows: [{
            sagger_code: confirmForm.value.sagger_code,
            tier: confirmForm.value.tier,
            piece_count: confirmForm.value.piece_count,
          }],
        };
        try {
          confirmResult.value = await api(
            `/api/carts/${confirmForm.value.cart_id}/confirm-load`,
            { method: "POST", body }
          );
          await load();
        } catch (e) { msg.value = e.message; }
      }
      onMounted(load);
      return {
        items, form, confirmForm, readiness, confirmResult, msg,
        create, occupy, release, checkReadiness, acquireLock, confirmLoad,
      };
    },
    template: `
    <div class="panel">
      <h3>窑车装窑</h3>
      <p class="muted">正式装窑确认须先扫入釉批号并在绑定记录在册；未绑定或釉批号与窑次戳错位一律拒绝。</p>
      <div class="row">
        <div><label>车号</label><input v-model="form.code" /></div>
        <div><label>层数</label><input type="number" v-model.number="form.shelf_tiers" /></div>
        <div><label>&nbsp;</label><button class="primary" @click="create">登记窑车</button></div>
      </div>
    </div>
    <div class="panel">
      <h3>装窑确认口</h3>
      <div class="row">
        <div><label>窑车ID</label><input type="number" v-model.number="confirmForm.cart_id" /></div>
        <div><label>釉料ID</label><input type="number" v-model.number="confirmForm.glaze_batch_id" /></div>
        <div><label>窑次ID</label><input type="number" v-model.number="confirmForm.firing_id" /></div>
        <div><label>匣钵</label><input v-model="confirmForm.sagger_code" /></div>
        <div><label>层位</label><input type="number" v-model.number="confirmForm.tier" /></div>
        <div><label>件数</label><input type="number" v-model.number="confirmForm.piece_count" /></div>
      </div>
      <div class="row" style="margin-top:10px">
        <div><label>互斥锁键</label><input v-model="confirmForm.lock_key" /></div>
        <div><label>&nbsp;</label><button class="ghost" @click="checkReadiness">核确认闸</button></div>
        <div><label>&nbsp;</label><button class="ghost" @click="acquireLock">先持锁</button></div>
        <div><label>&nbsp;</label>
          <button class="primary" :disabled="!(readiness && readiness.can_confirm)" @click="confirmLoad">确认装窑</button>
        </div>
      </div>
      <p v-if="readiness" :class="readiness.can_confirm ? 'tag-ok' : 'tag-bad'">
        {{ readiness.can_confirm ? '确认钮判读：可确认（绑定记录在册）' : '确认钮判读：禁止确认 — ' + readiness.reason }}
      </p>
      <p class="muted" v-if="readiness && readiness.binding">绑定窑次戳 {{ readiness.binding.run_no }}</p>
      <p class="tag-bad" v-if="msg">{{ msg }}</p>
      <p class="tag-ok" v-if="confirmResult">
        正式装窑已落库：釉批 {{ confirmResult.glaze_batch_no }} · 窑次 {{ confirmResult.run_no }} · {{ confirmResult.line_count }} 行
      </p>
    </div>
    <div class="panel">
      <h3>窑车台账</h3>
      <table>
        <thead><tr><th>ID</th><th>车号</th><th>层数</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="it in items" :key="it.id">
            <td>{{ it.id }}</td><td>{{ it.code }}</td><td>{{ it.shelf_tiers }}</td><td>{{ it.status }}</td>
            <td>
              <button class="ghost" @click="occupy(it.id)">装窑占用</button>
              <button class="ghost" @click="release(it.id)">释放</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="muted">“状态=loaded”只是窑车占用提示，装窑确认资格以绑定记录为准。</p>
    </div>`,
  });
}
