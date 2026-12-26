package exemplo.cobranca;

import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;

@RequestMapping("cobrancas")
public interface CobrancaApi {
    @PostMapping(path = "/{id}", produces = "application/json")
    String cobrar(@PathVariable("id") String id);

    @RequestMapping(value = "/{id}/status", method = RequestMethod.GET)
    String status(@PathVariable("id") String id);

    @GetMapping("/ativas")
    String ativas();

    @DeleteMapping("/{id}")
    void estornar(@PathVariable("id") String id);

    @PostMapping
    String criar(@RequestBody String corpo);

    @RequestMapping(value = "/remessa", method = {
        RequestMethod.GET,
        RequestMethod.POST
    })
    void remessa();

    @PostMapping(
        "/" +
        LOTE)
    void lote();

    String LOTE = "lote";
}
