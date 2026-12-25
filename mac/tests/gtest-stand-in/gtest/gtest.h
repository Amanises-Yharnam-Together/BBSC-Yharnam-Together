// SPDX-License-Identifier: GPL-2.0-or-later
// The part of GoogleTest's interface that upstream's co-op tests (emulator/tests/bloodborne) use,
// so that they build without fetching GoogleTest. mac/tests/CMakeLists.txt takes the real one
// when it is installed. A failed ASSERT_ returns from the function it is in, as GoogleTest's.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <iostream>
#include <limits>
#include <memory>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace testing {

class Test {
public:
    virtual ~Test() = default;
    virtual void TestBody() = 0;
    void Run() {
        SetUp();
        if (!fatal && !skipped) {
            TestBody();
        }
        TearDown();
    }
    static void SetUpTestSuite() {}
    static void TearDownTestSuite() {}

    static inline int failures = 0;   // of the running test
    static inline bool fatal = false; // an ASSERT_ failed
    static inline bool skipped = false;
    static inline std::vector<std::string> trace;

protected:
    virtual void SetUp() {}
    virtual void TearDown() {}
};

struct TestInfo {
    std::string suite, test;
    std::function<void()> run;
    std::function<void()> set_up_suite, tear_down_suite;
    const char* name() const {
        return test.c_str();
    }
};

class UnitTest {
public:
    static UnitTest* GetInstance() {
        static UnitTest instance;
        return &instance;
    }
    int random_seed() const {
        return seed;
    }
    const TestInfo* current_test_info() const {
        return current;
    }
    std::vector<TestInfo> tests;
    const TestInfo* current = nullptr;
    int seed = 1;
};

// Case derives from the fixture, so its (often protected) suite functions are within reach here.
template <typename Case>
bool Register(const char* suite, const char* test) {
    UnitTest::GetInstance()->tests.push_back({suite, test, [] { Case{}.Run(); },
                                              [] { Case::BbSetUpSuite(); },
                                              [] { Case::BbTearDownSuite(); }});
    return true;
}

template <typename T>
void Print(std::ostream& out, const T& value) {
    if constexpr (std::is_same_v<T, std::nullopt_t>) {
        out << "nullopt";
    } else if constexpr (requires { value.has_value(); *value; }) {
        if (value.has_value()) {
            Print(out, *value);
        } else {
            out << "nullopt";
        }
    } else if constexpr (std::is_same_v<T, unsigned char> || std::is_same_v<T, signed char>) {
        out << static_cast<int>(value);
    } else if constexpr (std::is_enum_v<T>) {
        out << static_cast<long long>(value);
    } else if constexpr (requires { out << value; }) {
        out << value;
    } else if constexpr (requires { value.begin(); value.end(); }) {
        out << "{";
        for (const auto& item : value) {
            Print(out, item);
            out << ", ";
        }
        out << "}";
    } else {
        out << "<" << sizeof(T) << " bytes>";
    }
}

class Message {
public:
    template <typename T>
    Message& operator<<(const T& value) {
        text << value;
        return *this;
    }
    Message& operator<<(std::ostream& (*manipulator)(std::ostream&)) {
        text << manipulator;
        return *this;
    }
    Message& operator<<(std::ios_base& (*manipulator)(std::ios_base&)) {
        text << manipulator;
        return *this;
    }
    std::string String() const {
        return text.str();
    }

private:
    std::ostringstream text;
};

// Reports when it is assigned: what a test streams into the message is there by then.
class Report {
public:
    Report(const char* file, int line, std::string what, bool fatal, bool skip = false)
        : file(file), line(line), what(std::move(what)), fatal(fatal), skip(skip) {}
    void operator=(const Message& message) const {
        if (skip) {
            Test::skipped = true;
            std::printf("skipped %s: %s\n", UnitTest::GetInstance()->current->name(),
                        message.String().c_str());
            return;
        }
        ++Test::failures;
        Test::fatal |= fatal;
        std::printf("%s:%d: %s %s\n", file, line, what.c_str(), message.String().c_str());
        for (const auto& scope : Test::trace) {
            std::printf("    in %s\n", scope.c_str());
        }
    }

private:
    const char* file;
    int line;
    std::string what;
    bool fatal, skip;
};

class ScopedTrace {
public:
    explicit ScopedTrace(std::string text) {
        Test::trace.push_back(std::move(text));
    }
    ~ScopedTrace() {
        Test::trace.pop_back();
    }
};

struct Outcome {
    bool ok;
    std::string text;
    explicit operator bool() const {
        return ok;
    }
};

template <typename A, typename B, typename Compare>
Outcome Check(const char* sign, const char* a_text, const char* b_text, const A& a, const B& b,
              Compare compare) {
    if (compare(a, b)) {
        return {true, {}};
    }
    std::ostringstream out;
    out << "expected " << a_text << " " << sign << " " << b_text << ", got ";
    Print(out, a);
    out << " and ";
    Print(out, b);
    return {false, out.str()};
}

// GoogleTest's: at most 4 units in the last place apart.
inline bool AlmostEqual(float a, float b) {
    if (std::isnan(a) || std::isnan(b)) {
        return false;
    }
    if (a == b) {
        return true;
    }
    float low = std::min(a, b);
    for (int i = 0; i < 4; ++i) {
        low = std::nextafter(low, std::numeric_limits<float>::infinity());
    }
    return low >= std::max(a, b);
}

inline bool Matches(std::string_view pattern, std::string_view text) {
    if (pattern.empty()) {
        return text.empty();
    }
    if (pattern[0] == '*') {
        return Matches(pattern.substr(1), text) ||
               (!text.empty() && Matches(pattern, text.substr(1)));
    }
    return !text.empty() && (pattern[0] == '?' || pattern[0] == text[0]) &&
           Matches(pattern.substr(1), text.substr(1));
}

// Arguments: --gtest_filter=PATTERN[:PATTERN...] and --gtest_list_tests.
inline int RunAll(int argc, char** argv) {
    std::string filter = "*";
    bool list = false;
    for (int i = 1; i < argc; ++i) {
        const std::string_view argument = argv[i];
        if (argument.starts_with("--gtest_filter=")) {
            filter = argument.substr(15);
        }
        list |= argument == "--gtest_list_tests";
    }
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    auto& unit = *UnitTest::GetInstance();
    unit.seed = static_cast<int>(std::hash<std::string>{}(argv[0]) % 100000);
    std::stable_sort(unit.tests.begin(), unit.tests.end(),
                     [](const auto& a, const auto& b) { return a.suite < b.suite; });
    int ran = 0, failed = 0, skipped = 0;
    std::vector<std::string> failed_names;
    const TestInfo* previous = nullptr;
    for (const auto& info : unit.tests) {
        const std::string name = info.suite + "." + info.test;
        bool wanted = false;
        std::istringstream patterns{filter};
        for (std::string pattern; std::getline(patterns, pattern, ':');) {
            wanted |= Matches(pattern, name);
        }
        if (!wanted) {
            continue;
        }
        if (list) {
            std::puts(name.c_str());
            continue;
        }
        if (previous == nullptr || previous->suite != info.suite) {
            if (previous != nullptr) {
                previous->tear_down_suite();
            }
            info.set_up_suite();
        }
        previous = unit.current = &info;
        Test::failures = 0;
        Test::fatal = Test::skipped = false;
        info.run();
        ++ran;
        skipped += Test::skipped;
        if (Test::failures != 0) {
            ++failed;
            failed_names.push_back(name);
            std::printf("FAILED %s\n", name.c_str());
        }
    }
    if (previous != nullptr) {
        previous->tear_down_suite();
    }
    if (!list) {
        std::printf("%d tests: %d passed, %d skipped, %d failed\n", ran, ran - failed - skipped,
                    skipped, failed);
        for (const auto& name : failed_names) {
            std::printf("  %s\n", name.c_str());
        }
    }
    return failed != 0 || (ran == 0 && !list);
}

} // namespace testing

#define BB_TEST_(suite, test, parent)                                                              \
    class suite##_##test##_Test : public parent {                                                  \
    public:                                                                                        \
        void TestBody() override;                                                                  \
        static void BbSetUpSuite() {                                                               \
            parent::SetUpTestSuite();                                                              \
        }                                                                                          \
        static void BbTearDownSuite() {                                                            \
            parent::TearDownTestSuite();                                                           \
        }                                                                                          \
        static const bool registered;                                                              \
    };                                                                                             \
    const bool suite##_##test##_Test::registered =                                                 \
        ::testing::Register<suite##_##test##_Test>(#suite, #test);                                 \
    void suite##_##test##_Test::TestBody()
#define TEST(suite, test) BB_TEST_(suite, test, ::testing::Test)
#define TEST_F(suite, test) BB_TEST_(suite, test, suite)

#define BB_EXPECT_(outcome)                                                                        \
    if (const ::testing::Outcome bb_outcome = (outcome); bb_outcome) {                             \
    } else                                                                                         \
        ::testing::Report(__FILE__, __LINE__, bb_outcome.text, false) = ::testing::Message()
#define BB_ASSERT_(outcome)                                                                        \
    if (const ::testing::Outcome bb_outcome = (outcome); bb_outcome) {                             \
    } else                                                                                         \
        return ::testing::Report(__FILE__, __LINE__, bb_outcome.text, true) = ::testing::Message()
#define BB_COMPARE_(a, b, sign)                                                                    \
    ::testing::Check(#sign, #a, #b, a, b, [](const auto& x, const auto& y) { return x sign y; })
#define BB_FLOAT_(a, b)                                                                            \
    ::testing::Check("~=", #a, #b, float(a), float(b), ::testing::AlmostEqual)
#define BB_NEAR_(a, b, error)                                                                      \
    ::testing::Check("near", #a, #b, double(a), double(b),                                         \
                     [&](double x, double y) { return std::fabs(x - y) <= double(error); })
#define BB_BOOL_(value, wanted)                                                                    \
    ::testing::Outcome {                                                                           \
        static_cast<bool>(value) == wanted, #value " is not " #wanted                              \
    }

#define EXPECT_TRUE(value) BB_EXPECT_((BB_BOOL_(value, true)))
#define EXPECT_FALSE(value) BB_EXPECT_((BB_BOOL_(value, false)))
#define EXPECT_EQ(a, b) BB_EXPECT_(BB_COMPARE_(a, b, ==))
#define EXPECT_NE(a, b) BB_EXPECT_(BB_COMPARE_(a, b, !=))
#define EXPECT_LT(a, b) BB_EXPECT_(BB_COMPARE_(a, b, <))
#define EXPECT_LE(a, b) BB_EXPECT_(BB_COMPARE_(a, b, <=))
#define EXPECT_GT(a, b) BB_EXPECT_(BB_COMPARE_(a, b, >))
#define EXPECT_GE(a, b) BB_EXPECT_(BB_COMPARE_(a, b, >=))
#define EXPECT_STREQ(a, b) BB_EXPECT_(BB_COMPARE_(std::string(a), std::string(b), ==))
#define EXPECT_FLOAT_EQ(a, b) BB_EXPECT_(BB_FLOAT_(a, b))
#define EXPECT_NEAR(a, b, error) BB_EXPECT_(BB_NEAR_(a, b, error))
#define ASSERT_TRUE(value) BB_ASSERT_((BB_BOOL_(value, true)))
#define ASSERT_FALSE(value) BB_ASSERT_((BB_BOOL_(value, false)))
#define ASSERT_EQ(a, b) BB_ASSERT_(BB_COMPARE_(a, b, ==))
#define ASSERT_NE(a, b) BB_ASSERT_(BB_COMPARE_(a, b, !=))
#define ASSERT_LT(a, b) BB_ASSERT_(BB_COMPARE_(a, b, <))
#define ASSERT_LE(a, b) BB_ASSERT_(BB_COMPARE_(a, b, <=))
#define ASSERT_GT(a, b) BB_ASSERT_(BB_COMPARE_(a, b, >))
#define ASSERT_GE(a, b) BB_ASSERT_(BB_COMPARE_(a, b, >=))
#define GTEST_SKIP()                                                                               \
    return ::testing::Report(__FILE__, __LINE__, {}, false, true) = ::testing::Message()
#define SCOPED_TRACE(text) const ::testing::ScopedTrace bb_scoped_trace(text)
