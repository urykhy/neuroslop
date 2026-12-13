#define BOOST_TEST_MODULE ExprSmokeTest
#include <boost/test/unit_test.hpp>

#include "engine.hpp"

BOOST_AUTO_TEST_CASE(engine_is_linked)
{
    BOOST_CHECK_NO_THROW(Expr::detail::engineBuildAnchor());
}
