#include "Bloom.hpp"
#include "bloom_cascade.hpp"
#include "clubcard.hpp"
#include "recsplit_bitmap.hpp"

#include <benchmark/benchmark.h>
#include <tsl/hopscotch_set.h>
#ifdef HAVE_MARISA
#include <marisa.h>
#endif

#include <chrono>
#include <deque>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <optional>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>

namespace {

namespace fs = std::filesystem;
using namespace demo;

// Measure requested live allocations, including bucket capacity, nodes and
// non-SSO strings. Do not mix in process RSS or shared query storage.
class Memory : public std::pmr::memory_resource {
    std::size_t bytes_ = 0;
    void* do_allocate(std::size_t bytes, std::size_t align) override
    {
        auto* p = std::pmr::new_delete_resource()->allocate(bytes, align);
        bytes_ += bytes;
        return p;
    }
    void do_deallocate(void* p, std::size_t bytes, std::size_t align) override
    {
        std::pmr::new_delete_resource()->deallocate(p, bytes, align);
        bytes_ -= bytes;
    }
    bool do_is_equal(const std::pmr::memory_resource& other) const noexcept override
    {
        return this == &other;
    }
public:
    template<class T> std::size_t total(const T&) const { return sizeof(T) + bytes_; }
};

struct Hash {
    using is_transparent = void;
    std::size_t operator()(std::string_view key) const noexcept { return hash(key, 71); }
};
struct Equal {
    using is_transparent = void;
    bool operator()(std::string_view a, std::string_view b) const { return a == b; }
};

class Trie {
    // Sparse byte trie, not a radix tree. Index zero is the root and null link.
    struct Node {
        uint32_t child = 0, sibling = 0;
        unsigned char byte = 0;
        bool terminal = false;
    };
    std::pmr::vector<Node> nodes_;
    uint32_t child(uint32_t parent, unsigned char byte) const
    {
        auto n = nodes_[parent].child;
        while (n && nodes_[n].byte != byte) n = nodes_[n].sibling;
        return n;
    }
public:
    explicit Trie(std::pmr::memory_resource* mem) : nodes_(mem) { nodes_.emplace_back(); }
    void insert(std::string_view key)
    {
        uint32_t parent = 0;
        for (unsigned char byte : key) {
            auto next = child(parent, byte);
            if (!next) {
                if (nodes_.size() == std::numeric_limits<uint32_t>::max())
                    throw std::runtime_error("too many trie nodes");
                next = static_cast<uint32_t>(nodes_.size());
                nodes_.push_back({0, nodes_[parent].child, byte, false});
                nodes_[parent].child = next;
            }
            parent = next;
        }
        nodes_[parent].terminal = true;
    }
    void compact() { nodes_.shrink_to_fit(); }
    bool contains(std::string_view key) const
    {
        uint32_t parent = 0;
        for (unsigned char byte : key) {
            parent = child(parent, byte);
            if (!parent) return false;
        }
        return nodes_[parent].terminal;
    }
};

#ifdef HAVE_MARISA
// A static, succinct byte trie. MARISA keeps query state in a separate Agent;
// the single-threaded benchmark reuses one (use one per thread in real code).
class MarisaTrie {
    marisa::Trie trie_;
    marisa::Agent agent_;
public:
    void build(const Strings& members)
    {
        marisa::Keyset keys;
        for (const auto& key : members) keys.push_back(key.data(), key.size());
        trie_.build(keys);
    }

    bool contains(std::string_view key)
    {
        agent_.set_query(key.data(), key.size());
        return trie_.lookup(agent_);
    }

    // MARISA reports its compact trie payload, not all private object or
    // capacity overhead. This is an estimate, unlike the PMR measurements.
    std::size_t memory_bytes() const { return sizeof(*this) + trie_.total_size(); }
};
#endif

void strip_cr(std::string& line)
{
    if (!line.empty() && line.back() == '\r') line.pop_back();
}

std::string dictionary_key(std::string_view line)
{
    std::string word;
    for (std::size_t i = 0; i < line.size(); ++i) {
        if (line[i] == '\t') break; // Optional morphology fields.
        if (line[i] == '\\' && i + 1 < line.size() && line[i + 1] == '/') ++i;
        else if (line[i] == '/') break; // Hunspell flags.
        word.push_back(line[i]);
    }
    return word;
}

void load(const fs::path& path, Strings& universe)
{
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open " + path.string());
    const bool dic = path.extension() == ".dic";
    std::string line;
    bool first = true;
    while (std::getline(in, line)) {
        strip_cr(line);
        if (first) {
            first = false;
            if (line.starts_with("\xef\xbb\xbf")) line.erase(0, 3);
            if (dic) {
                if (line.empty() || line.find_first_not_of("0123456789") != std::string::npos)
                    throw std::runtime_error("invalid dictionary count in " + path.string());
                continue; // Hunspell count is a sizing hint, not a limit.
            }
        }
        if (dic) line = dictionary_key(line);
        if (!line.empty()) universe.emplace_back(line);
    }
    if (!in.eof() || universe.empty())
        throw std::runtime_error("read error or no keys in " + path.string());
    std::sort(universe.begin(), universe.end(), Less{});
    universe.erase(std::unique(universe.begin(), universe.end()), universe.end());
    universe.shrink_to_fit();
}

struct Query { std::string_view key; bool member; };

struct Result {
    std::string_view label;
    std::size_t bytes, fp = 0, fn = 0, outside_hits = 0;
    std::optional<double> known_ns = {}, outside_ns = {};
};

struct Table {
    // A deque keeps pointers to timing cells valid as more rows are registered.
    std::deque<Result> rows;
    std::string path;
    std::size_t keys = 0, members = 0, trained = 0, exceptions = 0;
    std::size_t cascade_levels = 0, cascade_tail = 0;
    std::array<unsigned, Clubcard::blocks> ranks{};
    struct Build { std::string_view label; std::optional<double> ms = {}; };
    std::deque<Build> builds;
};

class TableReporter : public benchmark::BenchmarkReporter {
    struct Measurement { double divisor; std::optional<double>* cell; bool wall_time; };
    std::unordered_map<std::string, Measurement> timings_;
public:
    std::deque<Table> tables;
    bool failed = false;

    void track(std::string name, double divisor, std::optional<double>& cell, bool wall_time = false)
    {
        timings_.emplace(std::move(name), Measurement{divisor, &cell, wall_time});
    }

    bool ReportContext(const Context&) override { return true; }

    void ReportRuns(const std::vector<Run>& runs) override
    {
        for (const auto& run : runs) {
            if (run.skipped != benchmark::internal::NotSkipped) {
                GetErrorStream() << run.benchmark_name() << ": " << run.skip_message << '\n';
                failed = true;
                continue;
            }
            // A lookup iteration is a full shuffled query pass, whereas a
            // build iteration is one construction timed with a wall clock.
            const auto [divisor, cell, wall] = timings_.at(run.run_name.function_name);
            const double value = (wall ? run.GetAdjustedRealTime() : run.GetAdjustedCPUTime()) / divisor;
            if (run.run_type == Run::RT_Aggregate && run.aggregate_name == "median")
                *cell = value;
            else if (run.run_type == Run::RT_Iteration && !*cell)
                *cell = value;
        }
    }

    void Finalize() override
    {
        auto& out = GetOutputStream();
        const auto count_and_rate = [](std::size_t count, std::size_t denominator) {
            std::ostringstream s;
            s << count << " (";
            if (denominator) s << std::fixed << std::setprecision(2) << 100.0 * count / denominator << '%';
            else s << "n/a";
            s << ')';
            return s.str();
        };
        const auto timing = [&](const std::optional<double>& ns) {
            out << std::setw(12);
            if (ns) out << *ns;
            else out << '-';
        };
        for (const auto& t : tables) {
            const bool has_lookup = std::any_of(t.rows.begin(), t.rows.end(), [](const Result& r) {
                return r.known_ns || r.outside_ns;
            });
            const bool has_build = std::any_of(t.builds.begin(), t.builds.end(), [](const Table::Build& b) {
                return b.ms.has_value();
            });
            if (!has_lookup && !has_build) continue;
            out << '\n' << t.path << ": " << t.keys << " keys, " << t.members
                << " members, " << t.keys - t.members << " nonmembers, " << t.trained
                << " used for rank tuning, " << t.keys << " outside probes\n"
                << "Clubcard ranks by block:";
            for (auto k : t.ranks) out << ' ' << k;
            out << "; correction exceptions: " << t.exceptions
                << "; 2017 cascade levels: " << t.cascade_levels
                << "; exact tail keys: " << t.cascade_tail << '\n';
            if (has_lookup) out << std::left << std::setw(27) << "Structure" << std::right
                << std::setw(11) << "KiB" << std::setw(12) << "B/member" << std::setw(12) << "bit/member"
                << std::setw(17) << "U FP (rate)" << std::setw(10) << "U FN"
                << std::setw(18) << "OOV hits (rate)" << std::setw(12) << "U ns/op" << std::setw(12) << "OOV ns/op"
                << '\n' << std::string(131, '-') << '\n';
            for (const auto& r : t.rows) {
                if (!r.known_ns && !r.outside_ns) continue;
                out << std::left << std::setw(27) << r.label << std::right
                    << std::fixed << std::setprecision(2) << std::setw(11) << r.bytes / 1024.0;
                const std::optional<double> bytes_per_member = t.members
                    ? std::optional<double>(static_cast<double>(r.bytes) / t.members) : std::nullopt;
                timing(bytes_per_member);
                timing(bytes_per_member ? std::optional<double>(8 * *bytes_per_member) : std::nullopt);
                out << std::setw(17) << count_and_rate(r.fp, t.keys - t.members) << std::setw(10) << r.fn
                    << std::setw(18) << count_and_rate(r.outside_hits, t.keys)
                    << std::setprecision(1);
                timing(r.known_ns);
                timing(r.outside_ns);
                out << '\n';
            }
            if (has_build) {
                out << "\nConstruction (wall ms/build, prepared keys):\n" << std::fixed << std::setprecision(3);
                for (const auto& b : t.builds)
                    if (b.ms) out << "  " << std::left << std::setw(27) << b.label << *b.ms << '\n';
            }
        }
    }
};

class Workload {
    // Resources precede their containers so they outlive deallocation.
    Memory universe_mem;
    Memory club_mem, cascade_mem, recsplit_mem, set_mem, hash_mem, hop_mem, sorted_mem, trie_mem;
    using Word = std::pmr::string;
    Strings universe{&universe_mem};
    std::optional<Clubcard> card;
    std::optional<BloomCascade> cascade;
    std::optional<RecSplitBitmap> recsplit;
    std::pmr::set<Word, Less> tree{&set_mem};
    std::pmr::unordered_set<Word, Hash, Equal> hash_set{&hash_mem};
    tsl::hopscotch_set<Word, Hash, Equal, std::pmr::polymorphic_allocator<Word>> hop_set{
        std::pmr::polymorphic_allocator<Word>(&hop_mem)};
    Strings sorted{&sorted_mem};
    Trie trie{&trie_mem};
#ifdef HAVE_MARISA
    MarisaTrie marisa;
#endif
    std::optional<Bloom::Set> bloom;
    std::vector<std::string> outsiders;
    std::vector<Query> known, outside;
    Clubcard::Dataset dataset;

    bool in_universe(std::string_view key) const
    {
        return std::binary_search(universe.begin(), universe.end(), key, Less{});
    }

    template<class Lookup>
    static void register_lookup(TableReporter& reporter, const std::string& name,
                                const std::vector<Query>& queries, Lookup lookup,
                                const Result& result, std::size_t members, std::optional<double>& cell)
    {
        reporter.track(name, queries.size(), cell);
        benchmark::RegisterBenchmark(name, [&queries, &result, lookup, members](benchmark::State& state) {
            for (auto _ : state) {
                std::size_t hits = 0;
                for (const auto& q : queries) hits += lookup(q.key);
                // Consume each batch's result without a barrier per lookup.
                benchmark::DoNotOptimize(hits);
            }
            state.SetItemsProcessed(state.iterations() * static_cast<int64_t>(queries.size()));
            // Constant, untimed counters let the report generator consume
            // Google Benchmark JSON without parsing the console table.
            state.counters["queries_per_pass"] = queries.size();
            state.counters["universe_members"] = members;
            state.counters["resident_bytes"] = result.bytes;
            state.counters["universe_false_positives"] = result.fp;
            state.counters["universe_false_negatives"] = result.fn;
            state.counters["outside_hits"] = result.outside_hits;
        })->Unit(benchmark::kNanosecond);
    }

    template<class Filter>
    void register_build(TableReporter& reporter, const std::string& name, bool gated,
                        std::optional<double>& cell) const
    {
        reporter.track(name, 1'000'000, cell, true); // ns -> ms
        benchmark::RegisterBenchmark(name, [this, gated](benchmark::State& state) {
            using Clock = std::chrono::steady_clock;
            for (auto _ : state) {
                Memory mem;
                const auto start = Clock::now();
                Filter built(dataset, &mem);
                Strings gate(&mem);
                if (gated) {
                    // Same exact index as lookup uses, built from prepared,
                    // unique, shuffled key views. No file I/O or deduplication.
                    gate.reserve(known.size());
                    for (const auto& q : known) gate.emplace_back(q.key);
                    std::sort(gate.begin(), gate.end(), Less{});
                }
                benchmark::DoNotOptimize(built);
                benchmark::DoNotOptimize(gate);
                const auto stop = Clock::now();
                state.SetIterationTime(std::chrono::duration<double>(stop - start).count());
                // Destruction of the completed structures is not timed.
            }
            state.counters["universe_keys"] = known.size();
        })->UseManualTime()->Unit(benchmark::kNanosecond);
    }

public:
    Workload(const fs::path& path, std::size_t index, TableReporter& reporter)
    {
        load(path, universe);
        auto& table = reporter.tables.emplace_back();
        table.path = path.string();
        table.keys = universe.size();

        // There are no revocation labels in a dictionary. Simulate issuers
        // with different revocation rates, then sample labels to tune ranks.
        // Construction still needs all labels, including those outside the sample.
        constexpr std::array<unsigned, Clubcard::blocks> rates{0, 1, 2, 5, 10, 20, 80, 100};
        known.reserve(universe.size());
        outside.reserve(universe.size());
        outsiders.reserve(universe.size());
        for (const auto& key : universe) {
            const auto id = Clubcard::block_id(key);
            const bool member = hash(key, 2) % 100 < rates[id];
            const bool training = hash(key, 3) % 4 == 0;
            dataset[id].push_back({key, member, training});
            known.push_back({key, member});
            table.members += member;
            table.trained += training;

            // Reserve outsider storage before taking views, then synthesize a
            // distinct, verified miss rooted at each input key.
            auto& miss = outsiders.emplace_back(key);
            miss += '~';
            miss += std::to_string(known.size());
            miss += '?';
            while (in_universe(miss)) miss += '~';
            outside.push_back({miss, false});
        }
        std::mt19937 rng(2025);
        std::shuffle(known.begin(), known.end(), rng);
        std::shuffle(outside.begin(), outside.end(), rng);

        card.emplace(dataset, &club_mem);
        cascade.emplace(dataset, &cascade_mem);
        recsplit.emplace(dataset, &recsplit_mem);
        table.exceptions = card->exception_count();
        table.cascade_levels = cascade->levels();
        table.cascade_tail = cascade->tail_size();
        for (std::size_t i = 0; i < Clubcard::blocks; ++i) table.ranks[i] = card->rank(i);
        const auto n = table.members;
        hash_set.reserve(n);
        hop_set.reserve(n);
        sorted.reserve(n);
        if (n > (std::numeric_limits<unsigned>::max() - 7) / 12)
            throw std::runtime_error("too many members for Bloom::Set");
        bloom.emplace(static_cast<unsigned>(std::max<std::size_t>(1, (12 * n + 7) / 8) * 8));
        for (const auto& q : known) {
            if (!q.member) continue;
            tree.emplace(q.key);
            hash_set.emplace(q.key);
            // TSL's emplace constructs a temporary without allocator injection.
            hop_set.insert(Word(q.key, &hop_mem));
            sorted.emplace_back(q.key);
            trie.insert(q.key);
            bloom->insert(Bloom::hash(q.key));
        }
        std::sort(sorted.begin(), sorted.end(), Less{});
        trie.compact();
#ifdef HAVE_MARISA
        marisa.build(sorted);
#endif

        const auto prefix = std::to_string(index) + '/' + path.filename().string() + '/';
        const auto add = [&](std::string_view id, std::string_view label, std::size_t bytes,
                             auto lookup, bool exact_u = true, bool exact_oov = true) {
            // Validate every key, not just the sample or the timed batches.
            auto& r = table.rows.emplace_back(Result{label, bytes});
            for (const auto& q : known) {
                const bool hit = lookup(q.key);
                r.fp += hit && !q.member;
                r.fn += !hit && q.member;
            }
            for (const auto& q : outside) r.outside_hits += lookup(q.key);
            if (r.fn || (exact_u && r.fp) || (exact_oov && r.outside_hits))
                throw std::logic_error(path.string() + ": " + std::string(label) + " failed validation");
            const auto name = prefix + std::string(id);
            register_lookup(reporter, name + "/U", known, lookup, r, n, r.known_ns);
            register_lookup(reporter, name + "/OOV", outside, lookup, r, n, r.outside_ns);
        };

        add("Clubcard", "Clubcard (known U)", club_mem.total(*card),
            [this](std::string_view k) { return card->contains_known(k); }, true, false);
        add("GatedClubcard", "Clubcard + exact U gate", club_mem.total(*card) + universe_mem.total(universe),
            [this](std::string_view k) { return in_universe(k) && card->contains_known(k); });
        add("Cascade2017", "CRLite '17 cascade", cascade_mem.total(*cascade),
            [this](std::string_view k) { return cascade->contains_known(k); }, true, false);
        add("GatedCascade2017", "CRLite '17 + exact U gate", cascade_mem.total(*cascade) + universe_mem.total(universe),
            [this](std::string_view k) { return in_universe(k) && cascade->contains_known(k); });
        add("RecSplitBitmap", "RecSplit + bitmap", recsplit_mem.total(*recsplit),
            [this](std::string_view k) { return recsplit->contains_known(k); }, true, false);
        add("Bloom", "Bloom (12 bits/member)", bloom->memory_bytes(),
            [this](std::string_view k) { return bloom->test(Bloom::hash(k)); }, false, false);
        add("Set", "std::set", set_mem.total(tree),
            [this](std::string_view k) { return tree.contains(k); });
        add("UnorderedSet", "std::unordered_set", hash_mem.total(hash_set),
            [this](std::string_view k) { return hash_set.contains(k); });
        add("HopscotchSet", "tsl::hopscotch_set", hop_mem.total(hop_set),
            [this](std::string_view k) { return hop_set.contains(k); });
        add("SortedVector", "Sorted vector", sorted_mem.total(sorted),
            [this](std::string_view k) { return std::binary_search(sorted.begin(), sorted.end(), k, Less{}); });
        add("Trie", "Sparse byte trie", trie_mem.total(trie),
            [this](std::string_view k) { return trie.contains(k); });
#ifdef HAVE_MARISA
        add("Marisa", "MARISA static trie*", marisa.memory_bytes(),
            [this](std::string_view k) { return marisa.contains(k); });
#endif
        register_build<Clubcard>(reporter, prefix + "Clubcard/Build", false,
                                 table.builds.emplace_back(Table::Build{"Clubcard"}).ms);
        register_build<Clubcard>(reporter, prefix + "GatedClubcard/Build", true,
                                 table.builds.emplace_back(Table::Build{"Clubcard + exact U gate"}).ms);
        register_build<BloomCascade>(reporter, prefix + "Cascade2017/Build", false,
                                     table.builds.emplace_back(Table::Build{"CRLite '17 cascade"}).ms);
        register_build<BloomCascade>(reporter, prefix + "GatedCascade2017/Build", true,
                                     table.builds.emplace_back(Table::Build{"CRLite '17 + exact U gate"}).ms);
        register_build<RecSplitBitmap>(reporter, prefix + "RecSplitBitmap/Build", false,
                                       table.builds.emplace_back(Table::Build{"RecSplit + bitmap"}).ms);
    }
};

} // namespace

int main(int argc, char** argv)
{
    benchmark::Initialize(&argc, argv);
    int status = 0;
    TableReporter reporter;
    // Registered callbacks borrow their workload. Keep it alive until after
    // the registry has been cleared (also on validation or loading failures).
    std::vector<std::unique_ptr<Workload>> workloads;
    try {
        std::vector<fs::path> paths;
        for (int i = 1; i < argc; ++i) {
            if (std::string_view(argv[i]).starts_with('-'))
                throw std::runtime_error(std::string("unknown option: ") + argv[i]);
            paths.emplace_back(argv[i]);
        }
        if (paths.empty()) paths = {"data.txt", "en_US.dic", "ru_RU.dic"};
        for (const auto& path : paths)
            workloads.push_back(std::make_unique<Workload>(path, workloads.size() + 1, reporter));
        status = benchmark::RunSpecifiedBenchmarks(&reporter) == 0 || reporter.failed;
    } catch (const std::exception& e) {
        std::cerr << "error: " << e.what() << '\n';
        status = 1;
    }
    benchmark::ClearRegisteredBenchmarks();
    benchmark::Shutdown();
    return status;
}
