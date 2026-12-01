<?php
declare(strict_types=1);

// Runs helpers from unraid-plugin/include/lib.php for tests/test_unraid_php.py.
// Standard input holds a JSON list of calls: [{"function": "validDomain", "args": ["chat.example.com"]}].
// Standard output holds a JSON list with one result for each call.

ob_start();
require dirname(__DIR__) . '/unraid-plugin/include/lib.php';
$output = ob_get_clean();
if ($output !== '') {
    fwrite(STDERR, "lib.php printed output when loaded.\n");
    exit(2);
}
$calls = json_decode((string) stream_get_contents(STDIN), true, 512, JSON_THROW_ON_ERROR);
$results = [];
foreach ($calls as $call) {
    $results[] = ($call['function'])(...$call['args']);
}
echo json_encode($results, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
