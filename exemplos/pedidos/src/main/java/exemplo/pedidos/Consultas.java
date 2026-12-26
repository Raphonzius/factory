package exemplo.pedidos;

import exemplo.credito.CreditoGrpc;
import exemplo.credito.Pedido;
import exemplo.estoque.EstoqueGrpc;
import exemplo.estoque.Item;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpMethod;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestTemplate;

public class Consultas {
    private final RestClient rest = RestClient.create();
    private final RestTemplate antigo = new RestTemplate();
    private CreditoGrpc.CreditoBlockingStub credito;
    @Value("${cobranca.url}")
    private String url;

    public String status(String id) {
        return rest.get().uri(url + "/api/cobrancas/" + id + "/status").retrieve().body(String.class);
    }

    public String estornar(String id) {
        return antigo.exchange(url + "/api/cobrancas/{id}", HttpMethod.DELETE, null, String.class, id).getBody();
    }

    public String saude() {
        return rest.get().uri("/saude").retrieve().body(String.class);
    }

    public String externo() {
        return rest.post().uri("https://banco.example/v1/pix?x=1").retrieve().body(String.class);
    }

    public boolean credito(String id) {
        return credito.consultar(Pedido.newBuilder().setCliente(id).build()).getAprovado();
    }

    public void remessaComVerbo() {
        rest.method(HttpMethod.POST).uri("/api/cobrancas/remessa").retrieve().toBodilessEntity();
    }

    public void lerRemessa() {
        rest.get().uri("/api/cobrancas/remessa").retrieve().toBodilessEntity();
    }

    public void apagarRemessa() {
        rest.method(HttpMethod.DELETE).uri("/api/cobrancas/remessa").retrieve().toBodilessEntity();
    }

    public void verboDinamico(HttpMethod verbo) {
        rest.method(verbo).uri("/api/cobrancas/remessa").retrieve().toBodilessEntity();
    }

    public void baixarEstoque(EstoqueGrpc.EstoqueBlockingStub estoque) {
        estoque.baixar(Item.getDefaultInstance());
    }
}
