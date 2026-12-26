package exemplo.cobranca;

import exemplo.estoque.EstoqueGrpc;
import exemplo.estoque.Item;
import io.grpc.stub.StreamObserver;

public class EstoqueService extends EstoqueGrpc.EstoqueImplBase {
    @Override
    public void baixar(Item item, StreamObserver<Item> saida) {
        saida.onCompleted();
    }
}
