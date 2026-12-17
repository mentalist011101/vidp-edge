#include <linux/bpf.h>
#include <linux/pkt_cls.h>
/* Sortie : paquet consommé sans erreur pour l'émetteur (comme netem loss 100 %). */
__attribute__((section("tc/egress"), used)) int drop_egress(struct __sk_buff *skb) { return TC_ACT_STOLEN; }
/* Entrée : paquet jeté. */
__attribute__((section("tc/ingress"), used)) int drop_ingress(struct __sk_buff *skb) { return TC_ACT_SHOT; }
char _license[] __attribute__((section("license"), used)) = "GPL";
