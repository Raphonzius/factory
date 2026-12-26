package exemplo.pedidos;

public class PedidoService {
    private final Publicador publicador;
    private final CobrancaClient cobranca;
    private final Consultas consultas;

    public PedidoService(Publicador publicador, CobrancaClient cobranca, Consultas consultas) {
        this.publicador = publicador;
        this.cobranca = cobranca;
        this.consultas = consultas;
    }

    public void fechar(String id) {
        consultas.credito(id);
        cobranca.cobrar(id);
        publicador.criado(id);
    }
}
