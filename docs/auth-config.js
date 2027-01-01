/* Configuracao do servidor de login opcional do Legere Bot (pasta auth-server/).
 *
 *  - apiBase vazio ("") e apiBases vazio => site 100% estatico: o login usa PKCE
 *    direto no navegador e os registros (login, servidores, autorizacoes,
 *    verify_key) ficam apenas no localStorage deste navegador.
 *  - apiBase preenchido => o login passa pelo servidor (state + PKCE + client_secret
 *    no servidor), que guarda os registros e os envia automaticamente ao painel
 *    administrativo. Use a URL publica do servidor, sem barra no final.
 *  - apiBases: ["https://...", "https://..."] => varios servidores de login. Com 2
 *    ou mais URLs o site testa GET <servidor>/health em todos ao mesmo tempo e usa
 *    o que responder mais rapido (menor ping); se todos falharem, usa apiBase (se
 *    valido) ou o primeiro da lista. Com um unico servidor nao ha teste de ping.
 *    O servidor escolhido fica guardado na sessao do navegador (sessionStorage,
 *    chave ttsbot.auth_server) para o retorno do OAuth (?handoff=...) e as
 *    chamadas seguintes continuarem no mesmo servidor.
 *
 *  Opcionais: healthPath (caminho do teste de ping, padrao "/health") e
 *  pingTimeoutMs (tempo maximo de cada ping em ms, padrao 2500).
 *
 * Ex.: apiBase: "https://legere-auth.exemplo.com"
 * Ex.: apiBases: ["https://auth1.exemplo.com", "https://auth2.exemplo.com"]
 *
 * NUNCA coloque Client Secret neste arquivo: ele e publico (GitHub Pages).
 * Veja auth-server/README.md para publicar o servidor.
 */
window.LEGERE_AUTH_CONFIG = Object.freeze({
  apiBase: "https://legere-auth.wispbyte.app"
});
