import { defineComponent, ref, onMounted } from "vue";

export default defineComponent({
  name: "App",
  setup() {
    const offers = ref<any[]>([]);
    const loading = ref(false);

    const fetchOffers = async () => {
      loading.value = true;
      try {
        const res = await fetch("/api/job-offers");
        offers.value = await res.json();
      } catch (e) {
        console.error("Failed to fetch offers", e);
      } finally {
        loading.value = false;
      }
    };

    onMounted(fetchOffers);

    return () => (
      <div class="min-h-screen bg-slate-950 text-slate-100 p-6">
        <h1 class="text-3xl font-bold mb-6">Job Hunter AI</h1>
        <div class="flex gap-4 mb-6">
          <button
            class="px-4 py-2 bg-blue-600 hover:bg-blue-500 rounded text-white"
            onClick={fetchOffers}
          >
            Actualizar ofertas
          </button>
          <button
            class="px-4 py-2 bg-green-600 hover:bg-green-500 rounded text-white"
            onClick={() => window.open("http://127.0.0.1:8001/docs", "_blank")}
          >
            API Docs
          </button>
        </div>

        {loading.value ? (
          <p class="text-slate-400">Cargando ofertas...</p>
        ) : (
          <div class="grid gap-4">
            {offers.value.map((o: any) => (
              <div key={o.id} class="border border-slate-700 rounded-lg p-4 bg-slate-900">
                <h2 class="text-xl font-semibold">{o.title}</h2>
                <p class="text-slate-400">{o.company} — {o.location}</p>
                <p class="mt-2 text-sm">{o.description.slice(0, 200)}...</p>
                <a
                  href={o.url}
                  target="_blank"
                  class="text-blue-400 hover:underline mt-2 inline-block"
                >
                  Ver oferta
                </a>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  },
});
