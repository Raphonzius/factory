package exemplo.cobranca;

import org.springframework.web.bind.annotation.RestController;

@RestController
public class CobrancaController implements CobrancaApi {
    private final Calculo calculo = new Calculo();

    @Override
    public String cobrar(String id) {
        return calculo.total(id);
    }

    @Override
    public String status(String id) {
        return id;
    }

    @Override
    public String ativas() {
        return "";
    }

    @Override
    public void estornar(String id) {
    }

    @Override
    public String criar(String corpo) {
        return corpo;
    }

    @Override
    public void remessa() {
    }

    @Override
    public void lote() {
    }
}
