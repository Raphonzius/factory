package exemplo.pedidos;

import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;

@FeignClient(name = "cobranca", url = "${cobranca.url}", path = "/api/cobrancas")
public interface CobrancaClient {
    @PostMapping("/{pedido}")
    String cobrar(@PathVariable("pedido") String pedido);
}
