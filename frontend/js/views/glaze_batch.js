import { api } from "../api.js";
const { ref, onMounted, defineComponent } = Vue;
export function createGlazeBatch() {
  return defineComponent({
    name: "GlazeBatch",
    setup() {
      const items = ref([]);
      const bindings = ref([]);
      const form = ref({ batch_no: "", formula: "", note: "" });
      const bindForm = ref({ glaze_batch_id: 1, cart_id: 1, firing_id: 1 });
      const status = ref(null);
      const msg = ref("");
      async function load() {
        items.value = (await api("/api/glazes")).items || [];
        bindings.value = (await api("/api/glazes/bindings")).items || [];
      }
      async function create() {
        msg.value = "";
        try { await api("/api/glazes", { method: "POST", body: form.value }); await load(); }
        catch (e) { msg.value = e.message; }
      }
      async function close(id) { await api(`/api/glazes/${id}/close`, { method: "POST", body: {} }); await load(); }
      async function bind() {
        msg.value = "";
        try {
          await api(`/api/glazes/${bindForm.value.glaze_batch_id}/bind`, { method: "POST", body: bindForm.value });
          await scanStatus();
          await load();
        } catch (e) { msg.value = e.message; }
      }
      async function scanStatus() {
        msg.value = "";
        try {
          status.value = await api(
            `/api/glazes/${bindForm.value.glaze_batch_id}/bind-status?cart_id=${bindForm.value.cart_id}`
          );
        } catch (e) { status.value = null; msg.value = e.message; }
      }
      onMounted(load);
      return { items, bindings, form, bindForm, status, msg, create, close, bind, scanStatus };
    },
    template: `
    <div class="panel">
      <h3>釉料批次</h3>
      <p class="muted">釉批二维码须先扫入窑车编组并落绑定记录；窑车页的“已占用/可确认”提示不能替代绑定完成记录。</p>
      <div class="row">
        <div><label>批号</label><input v-model="form.batch_no" /></div>
        <div><label>配方</label><input v-model="form.formula" /></div>
        <div><label>备注</label><input v-model="form.note" /></div>
        <div><label>&nbsp;</label><button class="primary" @click="create">新建</button></div>
      </div>
      <p class="tag-bad" v-if="msg">{{ msg }}</p>
    </div>
    <div class="panel">
      <h3>釉批扫入窑车编组</h3>
      <div class="row">
        <div><label>釉料ID</label><input type="number" v-model.number="bindForm.glaze_batch_id" /></div>
        <div><label>窑车ID</label><input type="number" v-model.number="bindForm.cart_id" /></div>
        <div><label>窑次ID</label><input type="number" v-model.number="bindForm.firing_id" /></div>
        <div><label>&nbsp;</label><button class="primary" @click="bind">扫码绑定</button></div>
        <div><label>&nbsp;</label><button class="ghost" @click="scanStatus">核绑定状态</button></div>
      </div>
      <p v-if="status" :class="status.scanned ? 'tag-ok' : 'tag-bad'">
        釉批 {{ status.batch_no }} · 窑车 {{ status.cart_id }} ·
        {{ status.scanned ? '已扫入（绑定记录在册）' : '未扫入（无绑定记录）' }}
      </p>
      <p class="muted" v-if="status && status.binding">绑定窑次戳 {{ status.binding.run_no }}</p>
    </div>
    <div class="panel">
      <h3>釉料主档</h3>
      <table>
        <thead><tr><th>ID</th><th>批号</th><th>配方</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="it in items" :key="it.id">
            <td>{{ it.id }}</td><td>{{ it.batch_no }}</td><td>{{ it.formula }}</td><td>{{ it.status }}</td>
            <td><button class="ghost" v-if="it.status==='open'" @click="close(it.id)">关闭</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>绑定审计（釉批号与装窑行分册对读）</h3>
      <table>
        <thead><tr><th>ID</th><th>釉批号</th><th>窑车</th><th>窑次戳</th><th>绑定人</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="b in bindings" :key="b.id">
            <td>{{ b.id }}</td><td>{{ b.batch_no }}</td><td>{{ b.cart_code }}</td>
            <td>{{ b.run_no }}</td><td>{{ b.bound_by }}</td><td class="muted">{{ b.bound_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>`,
  });
}
