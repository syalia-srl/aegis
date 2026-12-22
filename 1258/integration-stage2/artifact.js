
const input = document.querySelector("input");
aegis.ready(({state,theme}) => {
  if (!theme) throw Error("missing theme");
  input.value = state?.response?.qty ?? 2;
  input.oninput = () => aegis.state({response:{qty:Number(input.value)}, view:{sort:"qty"}});
  document.body.dataset.ready = "yes";
});
aegis.onState(s => document.querySelector("output").value = String(s?.response?.qty));
